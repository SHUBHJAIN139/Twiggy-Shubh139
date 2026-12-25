# What You Built (3-Line Submission Summary)

Twiggy Genie lets users order safely from 120 restaurants and 3,000 dishes via a streaming web agent or any remote MCP client (`/mcp`), plus Genie Split-Table (`/split`) for group orders with exact paise splits and self-marked UPI links.
Built in Python with FastAPI, Pydantic, SQLite WAL, and the official `mcp` SDK (`2.4.1`), enforcing diet, allergens, ₹2,000/budget re-confirm, IST open-hours, prompt-injection stripping, and single-use `confirmation_id` state hashes in code.
Next: add voice/Hinglish ordering, Postgres persistence, and live inventory webhooks.
