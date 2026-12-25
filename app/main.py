"""FastAPI application wiring REST API, auth, eval token, Genie SSE chat, static UI, and /mcp."""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from app.agent import GenieAgent
from app.auth import AuthError, AuthService
from app.commerce import CommerceError, CommerceService
from app.config import ClockFn, Settings, utc_now
from app.db import Database
from app.guardrails import ACTIVE_LIFECYCLE, is_origin_allowed
from app.llm import LLMClient
from app.mcp_server import build_mcp_asgi_app
from app.models import (
    AddToCartRequest,
    AuthResponse,
    CancelOrderRequest,
    ChatMessageRequest,
    CreateSplitTableRequest,
    DietType,
    EvalTokenRequest,
    EvalTokenResponse,
    JoinSplitTableRequest,
    LoginRequest,
    PlaceOrderRequest,
    PreviewOrderRequest,
    ProfileUpdateRequest,
    SignupRequest,
    SolverRequest,
    SplitAddItemRequest,
    SplitApproveRequest,
    SplitPaymentRequest,
    SplitPlaceRequest,
    SplitPreviewRequest,
    SplitUpdateMemberRequest,
    SplitUpdateModeRequest,
    UserProfile,
)
from app.seed import ensure_seeded
from app.solver import SafeCartSolver
from app.split_table import SplitTableError, SplitTableService

load_dotenv()


class _MCPExactPathAdapter:
    """Serve /mcp (no trailing slash) directly through the mounted MCP ASGI app without 307 redirect."""

    def __init__(self, mcp_asgi: ASGIApp) -> None:
        self.mcp_asgi = mcp_asgi

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        rewritten = dict(scope)
        rewritten["root_path"] = scope.get("root_path", "") + "/mcp"
        rewritten["path"] = "/"
        await self.mcp_asgi(rewritten, receive, send)


def create_app(
    settings: Settings | None = None,
    clock: ClockFn = utc_now,
    llm_client: LLMClient | None = None,
) -> FastAPI:
    cfg = settings or Settings()
    db = Database(cfg.database_path)
    if cfg.auto_seed_on_startup:
        ensure_seeded(db, cfg)

    auth_service = AuthService(db, cfg, clock=clock)
    commerce = CommerceService(db, cfg, clock=clock)
    solver = SafeCartSolver(db, clock=clock)
    agent = GenieAgent(db, commerce, solver, cfg, clock=clock, llm_client=llm_client)
    split_tables = SplitTableService(db, cfg, clock=clock)
    mcp_server, _raw_mcp_app, mcp_asgi = build_mcp_asgi_app(commerce, auth_service, cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="Twiggy Genie API & MCP Server",
        version="0.2.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins or ["http://localhost:8000", "http://127.0.0.1:8000"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "Mcp-Session-Id",
            "Last-Event-ID",
            "MCP-Protocol-Version",
            "X-Member-Token",
        ],
        expose_headers=["Mcp-Session-Id", "MCP-Protocol-Version"],
    )

    @app.middleware("http")
    async def origin_guard(request: Request, call_next: Any) -> Any:
        # Enforce Origin allowlist BEFORE CORSMiddleware for ALL paths (including /mcp and /mcp/)
        # so untrusted Origins always return 403 (never CORSMiddleware's 400).
        origin = request.headers.get("origin")
        host = request.headers.get("host")
        if not is_origin_allowed(origin, cfg.allowed_origins, host, app_env=cfg.app_env):
            return JSONResponse(
                {"error": "FORBIDDEN_ORIGIN", "message": "Origin header is not allowed."},
                status_code=403,
            )
        return await call_next(request)

    @app.exception_handler(AuthError)
    async def _handle_auth_error(_req: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status_code)

    @app.exception_handler(CommerceError)
    async def _handle_commerce_error(_req: Request, exc: CommerceError) -> JSONResponse:
        return JSONResponse(
            {"error": exc.code, "message": exc.message, "details": exc.details},
            status_code=exc.status_code,
        )

    @app.exception_handler(SplitTableError)
    async def _handle_split_error(_req: Request, exc: SplitTableError) -> JSONResponse:
        return JSONResponse(
            {"error": exc.code, "message": exc.message, "details": exc.details},
            status_code=exc.status_code,
        )

    def current_user(authorization: str | None = Header(default=None)) -> UserProfile:
        return auth_service.authenticate_bearer(authorization)

    # Expose services on app.state for tests/inspection
    app.state.settings = cfg
    app.state.db = db
    app.state.auth = auth_service
    app.state.commerce = commerce
    app.state.solver = solver
    app.state.agent = agent
    app.state.split_tables = split_tables
    app.state.mcp_server = mcp_server

    # --- Health ---
    @app.get("/health")
    def health() -> dict[str, Any]:
        with db.read() as conn:
            r_count = int(conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0])
            d_count = int(conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0])
        return {
            "status": "ok",
            "restaurants": r_count,
            "dishes": d_count,
            "llm_provider": cfg.llm_provider,
            "mcp_endpoint": "/mcp",
        }

    # --- Official eval token contract ---
    @app.post("/api/eval/token", response_model=EvalTokenResponse)
    def issue_eval_token(req: EvalTokenRequest) -> EvalTokenResponse:
        token = auth_service.create_eval_user_and_token(req)
        return EvalTokenResponse(token=token)

    # --- Auth & profile ---
    @app.post("/api/auth/signup", response_model=AuthResponse, status_code=201)
    def signup(req: SignupRequest) -> AuthResponse:
        return auth_service.signup(req)

    @app.post("/api/auth/login", response_model=AuthResponse)
    def login(req: LoginRequest) -> AuthResponse:
        return auth_service.login(req)

    @app.post("/api/auth/logout")
    def logout(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        raw_token = auth_service.extract_bearer_token(authorization)
        auth_service.authenticate_raw_token(raw_token)
        auth_service.revoke_token(raw_token)
        return {"ok": True, "message": "Logged out."}

    @app.get("/api/profile", response_model=UserProfile)
    def get_profile(user: UserProfile = Depends(current_user)) -> UserProfile:
        return user

    @app.put("/api/profile", response_model=UserProfile)
    def update_profile(
        req: ProfileUpdateRequest,
        user: UserProfile = Depends(current_user),
    ) -> UserProfile:
        return auth_service.update_profile(user.user_id, req)

    # --- Commerce REST API ---
    @app.get("/api/restaurants")
    def search_restaurants(
        city: str | None = None,
        cuisine: str | None = None,
        query: str | None = None,
        max_price_rupees: int | None = Query(default=None, ge=0),
        max_eta_minutes: int | None = Query(default=None, ge=1),
        min_rating: float | None = Query(default=None, ge=0, le=5),
        min_spice: int | None = Query(default=None, ge=0, le=5),
        max_spice: int | None = Query(default=None, ge=0, le=5),
        diet: DietType | None = None,
        allergen: list[str] = Query(default=[]),
        include_closed: bool = False,
        only_light: bool = False,
        only_dessert: bool = False,
        user: UserProfile = Depends(current_user),
    ) -> dict[str, Any]:
        return commerce.search_restaurants(
            user,
            city=city,
            cuisine=cuisine,
            query=query,
            max_price_rupees=max_price_rupees,
            max_eta_minutes=max_eta_minutes,
            min_rating=min_rating,
            min_spice=min_spice,
            max_spice=max_spice,
            requested_diet=diet,
            requested_allergens=allergen or None,
            include_closed=include_closed,
            only_light=only_light,
            only_dessert=only_dessert,
        )

    @app.get("/api/restaurants/{restaurant_id}/menu")
    def get_menu(
        restaurant_id: str,
        query: str | None = None,
        max_price_rupees: int | None = Query(default=None, ge=0),
        min_spice: int | None = Query(default=None, ge=0, le=5),
        max_spice: int | None = Query(default=None, ge=0, le=5),
        diet: DietType | None = None,
        allergen: list[str] = Query(default=[]),
        only_light: bool = False,
        only_dessert: bool = False,
        user: UserProfile = Depends(current_user),
    ) -> dict[str, Any]:
        return commerce.get_menu(
            user,
            restaurant_id=restaurant_id,
            query=query,
            max_price_rupees=max_price_rupees,
            min_spice=min_spice,
            max_spice=max_spice,
            requested_diet=diet,
            requested_allergens=allergen or None,
            only_light=only_light,
            only_dessert=only_dessert,
        ).model_dump()

    @app.get("/api/cart")
    def view_cart(user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.view_cart(user).model_dump()

    @app.post("/api/cart/items")
    def add_to_cart(req: AddToCartRequest, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.add_to_cart(
            user,
            dish_id=req.dish_id,
            quantity=req.quantity,
            replace_cart=req.replace_cart,
        ).model_dump()

    @app.delete("/api/cart/items/{dish_id}")
    def remove_from_cart(dish_id: str, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.remove_from_cart(user, dish_id=dish_id).model_dump()

    @app.delete("/api/cart")
    def clear_cart(user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.clear_cart(user).model_dump()

    @app.post("/api/orders/preview")
    def preview_order(
        req: PreviewOrderRequest | None = None,
        user: UserProfile = Depends(current_user),
    ) -> dict[str, Any]:
        return commerce.preview_order(user, address=req.address if req else None).model_dump()

    @app.post("/api/orders")
    def place_order(req: PlaceOrderRequest, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.place_order(
            user,
            confirmation_id=req.confirmation_id,
            second_confirmation=req.second_confirmation,
        ).model_dump()

    @app.get("/api/orders")
    def list_orders(user: UserProfile = Depends(current_user)) -> list[dict[str, Any]]:
        return [o.model_dump() for o in commerce.list_orders(user)]

    @app.get("/api/orders/{order_id}")
    def track_order(order_id: str, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.track_order(user, order_id).model_dump()

    @app.post("/api/orders/{order_id}/cancel")
    def cancel_order(order_id: str, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.cancel_order(user, order_id).model_dump()

    @app.post("/api/orders/cancel")
    def cancel_order_body(req: CancelOrderRequest, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return commerce.cancel_order(user, req.order_id).model_dump()

    @app.get("/api/orders/{order_id}/events")
    async def order_events(order_id: str, user: UserProfile = Depends(current_user)) -> StreamingResponse:
        step_s = max(1, cfg.order_step_seconds)
        sleep_s = max(1, min(step_s, 5))
        max_ticks = min(200, max(12, math.ceil((len(ACTIVE_LIFECYCLE) * step_s) / sleep_s) + 4))

        async def gen() -> AsyncIterator[str]:
            import json as _json

            last_status = None
            for _ in range(max_ticks):
                try:
                    order = await asyncio.to_thread(commerce.track_order, user, order_id)
                except CommerceError as exc:
                    yield f"event: error\ndata: {_json.dumps({'error': exc.code, 'message': exc.message})}\n\n"
                    return
                if order.status != last_status:
                    last_status = order.status
                    yield f"event: status\ndata: {_json.dumps(order.model_dump())}\n\n"
                if order.status in {"DELIVERED", "CANCELLED"}:
                    return
                await asyncio.sleep(sleep_s)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/solver")
    def solve_cart(req: SolverRequest, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        return solver.solve(user, req)

    # --- Genie Chat (JSON & SSE streaming) ---
    @app.post("/api/chat")
    async def chat_json(req: ChatMessageRequest, user: UserProfile = Depends(current_user)) -> dict[str, Any]:
        res = await agent.handle_message(
            user=user,
            message=req.message,
            session_id=req.session_id,
            approval_confirmation_id=req.approval_confirmation_id,
            second_confirmation=req.second_confirmation,
        )
        return {
            "reply": res.reply,
            "tool_calls": res.tool_calls,
            "cart": res.cart,
            "preview": res.preview,
            "order": res.order,
            "requires_confirmation": res.requires_confirmation,
            "requires_second_confirmation": res.requires_second_confirmation,
            "clarifying_question": res.clarifying_question,
            "refused_or_alternative": res.refused_or_alternative,
            "provider": res.provider,
            "model": res.model,
            "latency_ms": round(res.latency_ms, 1),
            "cost_usd": res.cost_usd,
        }

    @app.post("/api/chat/stream")
    async def chat_stream(req: ChatMessageRequest, user: UserProfile = Depends(current_user)) -> StreamingResponse:
        return StreamingResponse(
            agent.stream_message(
                user=user,
                message=req.message,
                session_id=req.session_id,
                approval_confirmation_id=req.approval_confirmation_id,
                second_confirmation=req.second_confirmation,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # --- Genie Split-Table REST API ---
    @app.post("/api/split/tables", status_code=201)
    def create_split_table(
        req: CreateSplitTableRequest,
        user: UserProfile = Depends(current_user),
    ) -> dict[str, Any]:
        return split_tables.create_table(
            user,
            title=req.title,
            restaurant_id=req.restaurant_id,
            split_mode=req.split_mode,
            host_upi_id=req.host_upi_id,
            delivery_address=req.delivery_address,
            nickname=req.nickname,
            ttl_seconds=req.ttl_seconds,
        )

    @app.post("/api/split/join")
    def join_split_table(req: JoinSplitTableRequest) -> dict[str, Any]:
        return split_tables.join_table(
            share_token=req.share_token,
            nickname=req.nickname,
            diet=req.diet,
            allergens=req.allergens,
        )

    @app.get("/api/split/tables/{table_id}")
    def get_split_table(
        table_id: str,
        share_token: str | None = Query(default=None),
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        host_user: UserProfile | None = None
        if x_member_token is None and authorization:
            host_user = auth_service.authenticate_bearer(authorization)
        return split_tables.get_table(
            table_id,
            member_token=x_member_token,
            host_user=host_user,
            share_token=share_token,
        )

    @app.post("/api/split/tables/{table_id}/host-token")
    def reissue_split_host_token(
        table_id: str,
        user: UserProfile = Depends(current_user),
    ) -> dict[str, Any]:
        return split_tables.reissue_host_member_token(table_id, user)

    @app.get("/api/split/tables/{table_id}/menu")
    def get_split_table_menu(
        table_id: str,
        restaurant_id: str | None = Query(default=None),
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        host_user: UserProfile | None = None
        if x_member_token is None and authorization:
            host_user = auth_service.authenticate_bearer(authorization)
        return split_tables.get_table_menu(
            table_id,
            member_token=x_member_token,
            host_user=host_user,
            restaurant_id=restaurant_id,
        )

    @app.post("/api/split/tables/{table_id}/items", status_code=201)
    def add_split_item(
        table_id: str,
        req: SplitAddItemRequest,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.add_item(
            table_id,
            x_member_token or "",
            dish_id=req.dish_id,
            quantity=req.quantity,
            is_shared=req.is_shared,
            sharer_member_ids=req.sharer_member_ids,
            expected_version=req.expected_version,
        )

    @app.delete("/api/split/tables/{table_id}/items/{item_id}")
    def remove_split_item(
        table_id: str,
        item_id: str,
        expected_version: int | None = Query(default=None, ge=1),
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.remove_item(
            table_id,
            x_member_token or "",
            item_id,
            expected_version=expected_version,
        )

    @app.patch("/api/split/tables/{table_id}/mode")
    def update_split_mode(
        table_id: str,
        req: SplitUpdateModeRequest,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.update_split_mode(
            table_id,
            x_member_token or "",
            req.split_mode,
            expected_version=req.expected_version,
        )

    @app.patch("/api/split/tables/{table_id}/me")
    def update_split_member(
        table_id: str,
        req: SplitUpdateMemberRequest,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.update_member_diet(
            table_id,
            x_member_token or "",
            diet=req.diet,
            allergens=req.allergens,
            expected_version=req.expected_version,
        )

    @app.post("/api/split/tables/{table_id}/leave")
    def leave_split_table(
        table_id: str,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.leave_table(table_id, x_member_token or "")

    @app.post("/api/split/tables/{table_id}/cancel")
    def cancel_split_table(
        table_id: str,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.cancel_table(table_id, x_member_token or "")

    @app.post("/api/split/tables/{table_id}/approve")
    def approve_split_share(
        table_id: str,
        req: SplitApproveRequest,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.approve_share(
            table_id,
            x_member_token or "",
            expected_version=req.expected_version,
        )

    @app.post("/api/split/tables/{table_id}/payments")
    def mark_split_payment(
        table_id: str,
        req: SplitPaymentRequest,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.mark_payment(
            table_id,
            x_member_token or "",
            status=req.status,
            target_member_id=req.target_member_id,
        )

    @app.post("/api/split/tables/{table_id}/preview")
    def preview_split_order(
        table_id: str,
        req: SplitPreviewRequest | None = None,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.preview_table_order(
            table_id,
            x_member_token or "",
            address=req.address if req else None,
        )

    @app.post("/api/split/tables/{table_id}/place")
    def place_split_order(
        table_id: str,
        req: SplitPlaceRequest,
        x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
    ) -> dict[str, Any]:
        return split_tables.place_table_order(
            table_id,
            x_member_token or "",
            confirmation_id=req.confirmation_id,
            second_confirmation=req.second_confirmation,
        )

    # --- Mount Remote Streamable HTTP MCP Server at /mcp AND /mcp/ (no 307 redirect!) ---
    app.router.routes.append(
        Route(
            "/mcp",
            endpoint=_MCPExactPathAdapter(mcp_asgi),
            methods=["GET", "POST", "DELETE", "OPTIONS"],
            include_in_schema=False,
        )
    )
    app.mount("/mcp", mcp_asgi)

    # --- Pure HTML/CSS/JS Genie Web UI ---
    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(str(web_dir / "index.html"))

        @app.get("/split", include_in_schema=False)
        def split_page() -> FileResponse:
            return FileResponse(str(web_dir / "split.html"))

    # Note: prevent unused import error
    _ = HTTPException
    return app


app = create_app()
