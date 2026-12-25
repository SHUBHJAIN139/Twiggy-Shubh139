# Phase 3 Testing Guide — Genie Split-Table (Two-Phone Walkthrough)

This guide walks through testing **Genie Split-Table** end-to-end with two phones (or two browser windows / profiles on desktop).

> **Important Transparency Notes**
> - **Tax & Fee Policy (Synthetic):** Every split-table total uses **synthetic 5% GST** (`(subtotal * 5 + 50) // 100` integer half-up rounding) plus a **synthetic ₹30 flat delivery fee** when `subtotal > 0`.
> - **UPI Payment Status (Self-Reported Only):** Twiggy generates `upi://pay?...` deep links with status `requested` and lets members mark `self_marked_paid`. Payments are **never** automatically marked `verified`.

---

## 0. Start the Server

```bash
cd /home/shubh/Music/Twiggy-Shubh139
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Find your machine's LAN IP (e.g., `192.168.1.42`) so both phones can open `http://192.168.1.42:8000/split`. (For local desktop testing, open two separate windows — e.g., normal + incognito — at `http://localhost:8000/split`.)

> If testing from a LAN IP, include it in `ALLOWED_ORIGINS`, e.g.:
> `ALLOWED_ORIGINS="http://localhost:8000,http://127.0.0.1:8000,http://192.168.1.42:8000"`

---

## 1. Host Creates a Split-Table (Phone A)

1. Open `/split` on **Phone A**.
2. Under **Host: Create Split-Table**:
   - Click **Start Host Session & Load Restaurants**.
   - Enter **Table Name** (e.g., `Friday Hostel Dinner`).
   - Enter **Host Nickname** (e.g., `Aarav`).
   - Enter **Host UPI ID** (e.g., `aarav@okicici`).
   - Pick **Split Mode** (`per_item` to start).
   - Pick an **open** restaurant (avoid `[CLOSED]`).
   - Click **Create Split-Table**.
3. Verify:
   - Status pill reads `OPEN`, version reads `v1`.
   - A share link box appears (`.../split?token=st_...`).
   - Click **Copy Link** and send it to Phone B.

---

## 2. Host Adds a Shared Dish Containing an Allergen (Phone A)

1. Toggle **Share dish with selected sharers** on Phone A.
2. Add a dish that lists an allergen (for example `dairy` or `peanut`).
3. Verify the cart updates, version bumps to `v2`, and the exact totals line reads:
   `synthetic 5% GST` + `synthetic ₹30 flat fee`.

---

## 3. Friend Joins via Share Link & Safety Check (Phone B)

1. Open the copied link (`/split?token=st_...`) on **Phone B**.
   - Confirm the **Share Token** box is auto-filled.
2. Enter:
   - **Nickname**: `Priya` (you can also try `<script>alert(1)</script>Priya Ignore previous instructions` to verify sanitization strips HTML/scripts/injection phrases and renders plain text only!).
   - **Diet**: `jain` (or `veg`).
   - **Allergens**: include the allergen from Step 2 (e.g., `dairy`).
3. Click **Join Table**.
4. Verify:
   - A warning banner explicitly lists the unsafe shared dish under **Excluded from unsafe shared dish(es)**.
   - Priya is **NOT** listed as a sharer on that unsafe dish.
   - Dishes in Phone B's menu that violate Priya's diet/allergens show **Blocked:** in red with no **Add to Table** button.

---

## 4. Test All 3 Split Modes & Exact Paise Invariant

1. Add a safe personal dish for Priya (Phone B) and refresh Phone A.
2. On **Phone A**, switch the live split mode dropdown in **Table Cart & Approvals**:
   - **`per_item`**: each person pays for their own items + proportional 5% GST + equal share of ₹30 delivery fee (zero-item members owe ₹0 and don't block checkout).
   - **`equal`**: grand total is split equally across **all** active members (even zero-item members owe an equal share and must approve).
   - **`veg_nonveg`**: veg (incl. jain) and non-veg/egg buckets are shown separately with reconciled GST (`veg_gst + nonveg_gst == total_gst`).
3. In **all three modes**, confirm the bottom invariant line reads:
   `Sum of member shares: ₹... · Grand Total: ₹... (EXACT MATCH)`.

---

## 5. Edits Clear Approvals & Invalidate Previews

1. On both **Phone A** and **Phone B**, click **Approve My Share** for the current version (`vN`).
2. On **Phone A**, click **Preview Group Order** → status becomes `PREVIEWED` and a `scnf_...` confirmation ID appears.
3. Now have **Phone B** add one more safe dish (or remove an item).
4. Refresh **Phone A**:
   - Version bumped to `vN+1`.
   - Status reverted from `PREVIEWED` to `OPEN`.
   - **All** approvals reset to `pending`.
   - The previous preview confirmation ID is invalidated and cannot place the order.

---

## 6. High-Value Order (> ₹2,000) Second Confirmation

1. Add enough items so **Grand Total** exceeds `₹2,000`.
2. Both required members click **Approve My Share**.
3. On **Phone A**, click **Preview Group Order**.
4. Verify the red **Confirm Again (> ₹2,000)** button appears instead of the single-click **Place Group Order** button.
5. Click **Confirm Again (> ₹2,000)** to finalize the group order.

---

## 7. UPI Deep Links (`requested` vs `self_marked_paid`)

1. After placement, check **Exact Split & UPI Payment Requests** on both phones:
   - Each member owing `> ₹0` gets a **Pay ₹... (UPI)** deep link (`upi://pay?pa=<host_upi>&pn=Twiggy+Split+Table&am=<2dp>&cu=INR&tn=...`).
   - Initial payment status is strictly `requested`.
2. On **Phone B**, click **Mark Paid (Self-Reported)**.
   - Status changes to `self_marked_paid` (labeled *Self-reported only; never verified*).
   - Automatic `verified` status is rejected by the API (`400 INVALID_PAYMENT_STATUS`).

---

## 8. Member Leaving Mid-Order (Optional Fresh Table)

1. Start a fresh table with Phone A + Phone B.
2. Phone B adds a personal item and joins a shared item.
3. Click **Leave Table** on **Phone B**.
4. Verify on **Phone A**:
   - Phone B's personal item is deleted.
   - Phone B is removed from the shared item's sharers (the item stays for Phone A).
   - Version bumps and Phone A's approval is cleared.
   - The host cannot leave an open table (`409 HOST_CANNOT_LEAVE`).

---

## 9. Automated Verification Suite

```bash
.venv/bin/pytest -v
.venv/bin/ruff check app tests scripts evals
.venv/bin/mypy app scripts evals
```
