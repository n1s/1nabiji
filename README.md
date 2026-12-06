# 1nabiji — Mandate-Guarded Voice Grocery Agent for Georgian Seniors

**[English](#english) | [ქართული](#georgian)**

> Built for the **GAIA National AI Hackathon 2026** (Agentic Payments & E-Commerce) and the **Superteam Georgia Solana Track**.  
> Covers all 5 GAIA directions (`01 Mandates & Human Control`, `02 Agent Security & Red-Teaming`, `03 Agent-Ready Georgian Merchant`, `04 Georgian Shopping Agent`, `05 Post-Purchase Refunds & Disputes`) and **Solana Autonomous Agentic Payments, Programmable Control, x402 V2, On-Chain Verification & 2-of-3 Multisig Escrow**.

> **Naming note:** *1nabiji* is a hackathon demo store name ("one step closer"). It is **not** affiliated with, endorsed by, or connected to 2 Nabiji.

---

<a id="english"></a>
## English

### 1. Problem & Target Customer
- Many older adults in Georgia are comfortable speaking Georgian over voice chat or phone, but struggle with complex grocery apps, web checkouts, and card flows.
- Giving an AI agent direct access to a bank card or wallet is unsafe: product descriptions can contain **Prompt Injection** attacks, spending limits can be bypassed, and families have no visibility or kill-switch.
- Georgian e-commerce relies on local banking rails and does not natively support agentic payment protocols (**AP2**, **UCP**, **x402**).

**Target customer:** an adult child who wants an elderly parent in Georgia to order groceries independently in Georgian, while keeping programmable financial limits, biometric approval, and instant freeze control.

---

### 2. Solution Overview
1. **Georgian Voice & Chat Shopping (`/`):** The parent speaks Georgian into the microphone (or taps quick Georgian phrases). Speech is transcribed in real time, and the agent reads the cart back in natural Georgian via **ElevenLabs (`eleven_v4_turbo`)**.
2. **Untrusted LangGraph Dual-LLM Agent (`backend/agent/`):** Searches local Tbilisi catalogs (`1,444+` items) via **MCP (JSON-RPC 2.0)** and **UCP**, compares prices, proposes substitutes, and builds the cart. **The agent never imports `payment` and holds zero private keys.**
3. **Independent Guard & AP2 Mandates (`backend/guard/`):** Independently re-verifies the canonical merchant `cart_hash`, checks live NBG GEL/USD FX rates, sanitizes untrusted product text via **Dual-LLM Quarantine**, enforces family-signed **Ed25519 AP2 mandates**, and writes every event to an append-only **SHA-256 hash-chain audit log**.
   - Within auto-limit (`<= 40 GEL`): auto-approved and settled.
   - Above auto-limit (`> 40 GEL`): pauses for family approval via **Telegram Mini App (`BiometricManager` fingerprint confirmation)** or the Family Dashboard (`/family`).
   - Blocked categories (`alcohol`, `tobacco`), tampered totals/mandates, or prompt injections: **blocked & logged**.
4. **Dual Settlement Rails (`backend/solana_rail/` & `backend/payment/`):**
   - **Solana Devnet (`solana_x402_escrow`):** `HTTP 402 Payment Required` (**x402 V2**) → Guard single-use Ed25519 token → atomic SPL `TransferChecked` + `SPL Memo` into a **2-of-3 SPL Multisig Escrow** → 5-step Devnet RPC verification → `HTTP 200` + live Explorer link.
   - **Georgian Bank Sandboxes (`tbc_sandbox_gel`):** Flitt (`pay.flitt.com`, test merchant `1549901`) and TBC Sandbox with idempotency keys, callback re-verification, and rejection recovery.
5. **Post-Purchase Vision Defect Refunds:** If a delivered item is damaged, the parent uploads a photo. An isolated **Vision LLM** (`qwen/qwen3.8-27b`) verifies the defect, Guard enforces the `25 GEL` refund cap, and funds return via **2-of-3 SPL Multisig Escrow** (`Child + Guard`) or the GEL sandbox.

---

### 3. System Architecture

The MVP is a **FastAPI modular monolith** (`backend/app/main.py`) with strict domain boundaries and shared Pydantic contracts (`contracts/app_contracts/schemas.py`):

```mermaid
flowchart LR
  U[Parent: Georgian Voice / Chat] --> AG[Agent: LangGraph Dual-LLM + Vision]
  AG -->|MCP / UCP| ST[Merchant: 1nabiji Catalog + x402 V2]
  AG -->|payment intent| PO[Guard / Policy: Ed25519 AP2 + Firewall]
  PO --> MA[(Signed Mandate + SHA-256 Audit Log)]
  PO -->|HITL > 40 GEL| AP[Family Dashboard / Telegram Biometrics]
  AP -->|approve / SPL Revoke| PO
  PO -->|single-use Ed25519 token| PY[Payment Adapter]
  PY -->|x402 V2 + 2-of-3 Escrow| SOL[Solana Devnet]
  PY -->|sandbox pay & refund| GEL[Flitt / TBC Sandbox]
  SOL -->|confirmed TX| PO
  GEL -->|verified callback| PO
```

#### Repository Structure
```text
backend/
  app/                # FastAPI monolith, contract facades, voice gateway, Telegram Biometry channel
  agent/              # LangGraph Dual-LLM planner, QuarantineExtractor, Vision defect inspector, SQLite history
  guard/              # Independent Policy & Firewall, Ed25519 AP2 mandates, NBG FX feed, SHA-256 audit log
  merchant/           # 1nabiji catalog (Wolt + 2Nabiji snapshot), MCP JSON-RPC 2.0, UCP, x402 V2 server
  payment/            # Zero-bypass payment executor (HTTP 403 without Guard token), Flitt/TBC & x402 clients
  solana_rail/        # Key-separated FamilyOwnerWallet vs PaymentDelegateView, SPL Approve/Revoke, 2-of-3 Multisig
contracts/
  app_contracts/      # Shared Pydantic schemas across modules and channels
frontend/             # Georgian-first Parent Chat (/), Family Dashboard (/family), Telegram Mini App
client/               # Native Telegram BiometricManager Mini App & client helpers
tests/                # Unit, contract, Solana Stages 1–3, Stage 5 monolith, and 9/9 Red-Team suites
```

---

### 4. Solana Integration & Live Devnet Verification (Superteam Track)

Solana is a core functional execution and control layer in the agentic workflow:
- **Key Separation (`FamilyOwnerWallet` vs. `PaymentDelegateView`):** The family owner's Devnet keypair (`keys_family/`) is strictly isolated from the payment executor (`keys_delegate/`), which only holds a bounded **SPL Token Delegate** allowance.
- **x402 V2 Agentic Checkout:** `merchant/` issues `HTTP 402` with `PAYMENT-REQUIRED`; `payment/` obtains Guard's Ed25519 authorization, executes an atomic Devnet `TransferChecked + SPL Memo`, and `merchant/` verifies the transaction via Devnet RPC before returning `HTTP 200`.
- **Native 2-of-3 SPL Multisig Escrow (`Child + Guard + Merchant`):** Delivery settlement requires `Guard + Merchant`; dispute/defect refunds require `Child + Guard`; single-key (`1-of-3`) attempts are rejected.
- **Instant On-Chain Emergency Freeze (`SPL Token Revoke`):** One tap on **Freeze** in `/family` revokes the delegate authority on Devnet and immediately halts all agent spending.

#### Live Verifiable Solana Devnet Links
- **Family Owner Wallet:** [B9NRzjee5vL8EEVouN863BfKaCdF78Vr5t95Gpr9iYfm](https://explorer.solana.com/address/B9NRzjee5vL8EEVouN863BfKaCdF78Vr5t95Gpr9iYfm?cluster=devnet)
- **Live x402 V2 Delegated Checkout (`TransferChecked + SPL Memo`):** [Explorer TX](https://explorer.solana.com/tx/AF8wXqffXufqfntzBDynWmhDDKd1AzgNxt14WwmkAPFTqHFg1mYHAn8iQw79xueipRxSx3MWzPg9f6H3mqLvH2G?cluster=devnet)
- **Live 2-of-3 Multisig Escrow Dispute Refund:** [Explorer TX](https://explorer.solana.com/tx/4sfdHTZ7pP5478p7kQS9eaLB4RweSrYEuUeC48xs4B8Gu7bMXqNKJKK1k5obzagTYxxyDVgKZ3rV3CvtN46rTZPF?cluster=devnet)
- **Live SPL Token Delegate Approve:** [Explorer TX](https://explorer.solana.com/tx/1jQkYAzLnq9UcaXYyUmZd5BMbX7yZKRMGMuwSoqK6ugWgUdrN8PUuJv3os66wHZJBpE7XdfEqexFy8d81kJZqkV?cluster=devnet)
- **Live 2-of-3 SPL Multisig Escrow Init:** [Explorer TX](https://explorer.solana.com/tx/4oYQbCXBeCgiJ2RtUHAiswPbJyARoWZRTGaK3cDf1LHvSuv4eMwQziBWQd8ysDptaiN5dtHHgdc8WzSPweF5cuuq?cluster=devnet)
- **Live Devnet USDC Replenish:** [Explorer TX](https://explorer.solana.com/tx/34Sr8i5VNXZKnPvbQ59V9uJy3r7pn77C3W24nqiGCN3czc2L4rgU6vfZbbEYSzjf9ahokq2LdiHEP9ZBNyowpXM?cluster=devnet)

---

## 4. Mandates and human control

### 5. How AI Is Used & What Is Real vs. Test / Mock

- **Shopping Planner & Vision Defect Inspector:** `qwen/qwen3.8-27b` (dynamic tool calling over MCP/UCP, Georgian price comparison, substitutions, and photo defect verification).
- **Quarantine & Guard Firewall:** `openai/gpt-oss-20b` + deterministic safety floor (strips prompt injections before they reach the planner; enforces limits, categories, and `cart_hash`).
- **Georgian Voice:** Real-time Georgian Speech-to-Text + **ElevenLabs (`eleven_v4_turbo`)** Georgian Text-to-Speech.

| Component | Status |
|---|---|
| Tbilisi grocery catalog (`1,444+` items) | **Real** Tbilisi store data (Wolt search + 2Nabiji snapshot) |
| 1nabiji store, orders & courier delivery | **Simulated** merchant backend (MCP + UCP + x402 V2) |
| Solana payments, SPL Approve/Revoke & 2-of-3 Escrow | **Live Solana Devnet** — test funds only, zero mainnet |
| Georgian bank payments | **Sandbox only** (Flitt test merchant `1549901` + TBC Sandbox + mock fallback) |
| Ed25519 AP2 Mandates & SHA-256 Audit Log | **Real** cryptographic signatures and hash-chain in SQLite |
| LangGraph Agent, Quarantine, Vision & Georgian Voice | **Real** running code |
| Telegram HITL Approval (`BiometricManager`) | **Real** `aiogram 3` bot & Telegram Mini App |

---

### 6. Setup & Run

#### Prerequisites
- Python `>= 3.11` and [`uv`](https://docs.astral.sh/uv/) (or `pip`)

```bash
git clone https://github.com/n1s/1nabiji.git
cd 1nabiji
cp .env.example .env
# Add your sandbox / API keys to .env (never commit .env)

uv sync --all-groups
PYTHONPATH=backend:contracts CLIENT_UI_DIR=./frontend uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- **Parent Shopping & Voice UI:** `http://127.0.0.1:8000/`
- **Family Dashboard (Dual Balances GEL/USDC + SOL, Limits, Approvals, Audit, Freeze):** `http://127.0.0.1:8000/family`
- **Telegram Biometric Mini App:** `http://127.0.0.1:8000/api/channels/telegram/biometry`
- **API Docs:** `http://127.0.0.1:8000/docs`

#### Run Tests
```bash
CLIENT_UI_DIR=./frontend uv run pytest -v
```
- **111+ automated tests passing**, including the **9/9 Red-Team adversarial suite** (`tests/redteam/test_redteam_suite.py`).

---

### 7. Team & License
- **Konstantin Kuzmichev** — System Architecture, Independent Guard (Ed25519 AP2, Dual-LLM Quarantine, SHA-256 Audit), Solana Devnet Rail (`x402 V2`, SPL Delegate/Revoke, 2-of-3 Multisig Escrow), LangGraph Agent & Vision Refunds
- **n1s** — Product & Georgian E-Commerce Context, Merchant Catalog & MCP/UCP, Georgian-First Frontend UI, Voice & Telegram Biometry UX, Deployment & Demo

**License:** MIT

---

<a id="georgian"></a>
## ქართული (Georgian)

### 1. პრობლემა და მიზნობრივი მომხმარებელი
- საქართველოში ბევრი ხანდაზმული ადამიანი თავისუფლად საუბრობს ხმით, მაგრამ უჭირს რთული სასურსათო აპლიკაციების, კალათისა და ბარათით გადახდის გავლა.
- ხელოვნურ ინტელექტზე საბანკო ბარათზე ან საფულეზე პირდაპირი წვდომის მიცემა სარისკოა: პროდუქტის აღწერაში შეიძლება იმალებოდეს **Prompt Injection** შეტევა, დაირღვეს ლიმიტები, ხოლო ოჯახს არ ჰქონდეს კონტროლი.
- ქართული ონლაინ მაღაზიები ადგილობრივ საბანკო ინფრასტრუქტურას იყენებენ და არ აქვთ აგენტური პროტოკოლების (**AP2**, **UCP**, **x402**) მხარდაჭერა.

**მიზნობრივი მომხმარებელი:** შვილი, რომელსაც სურს, რომ მისმა ხანდაზმულმა მშობელმა საქართველოში დამოუკიდებლად, ქართული ხმით შეუკვეთოს პროდუქტები — უსაფრთხოდ, პროგრამირებადი ლიმიტებითა და ოჯახის კონტროლით.

---

### 2. გადაწყვეტა
1. **ქართული ხმოვანი და ჩატის შოპინგი (`/`):** მშობელი საუბრობს ქართულად მიკროფონში ან იყენებს სწრაფ ფრაზებს. სისტემა აღიქვამს ქართულ მეტყველებას და პასუხს ბუნებრივ ქართულ ენაზე აჟღერებს **ElevenLabs (`eleven_v4_turbo`)**-ის საშუალებით.
2. **არასანდო AI აგენტი (`backend/agent/`):** **LangGraph Dual-LLM** აგენტი ეძებს პროდუქტებს თბილისის მაღაზიებში (`1,444+` პროდუქტი) **MCP** და **UCP** პროტოკოლებით, ადარებს ფასებს და აწყობს კალათას. **აგენტს არ აქვს წვდომა გადახდის მოდულსა და პირად გასაღებებზე.**
3. **დამოუკიდებელი Guard და AP2 მანდატები (`backend/guard/`):** დამოუკიდებლად ამოწმებს მაღაზიის `cart_hash`-ს, ეროვნული ბანკის (NBG) GEL/USD კურსს, ბლოკავს **Prompt Injection**-ს (**Dual-LLM Quarantine**), იცავს ოჯახის მიერ ხელმოწერილ **Ed25519 AP2** მანდატს და ყველა მოქმედებას იწერს უცვლელ **SHA-256** აუდიტის ჯაჭვში:
   - ავტო-ლიმიტის ფარგლებში (`<= 40 ₾`): ავტომატური დადასტურება და გადახდა.
   - ლიმიტზე მაღლა (`> 40 ₾`): ჩერდება და ოჯახს მისდის შეტყობინება **Telegram Mini App**-ში თითის ანაბეჭდით დასადასტურებლად (**BiometricManager**).
   - აკრძალული კატეგორია (ალკოჰოლი, თამბაქო), შეცვლილი ფასი ან შეტევა: **მყისიერი ბლოკირება და ჩაწერა აუდიტში**.
4. **ორმაგი გადახდის სისტემა (`Solana Devnet` + ქართული ბანკების Sandbox):**
   - **Solana Devnet (`x402 V2` + `2-of-3 Multisig Escrow`):** ატომური USDC გადარიცხვა `SPL Memo`-თი, დელეგირებული ლიმიტით (`SPL Approve`) და ერთი დაჭერით **საგანგებო გაყინვით (`SPL Revoke`)** — 100% გადამოწმებადი Solana Explorer-ზე.
   - **Flitt / TBC Sandbox:** სატესტო ლარის გადახდები იდემპოტენტურობის გასაღებითა და უსაფრთხო დაბრუნებით.
5. **დაბრუნება დეფექტის ფოტოთი (Vision LLM):** დაზიანებული პროდუქტის შემთხვევაში მომხმარებელი ტვირთავს ფოტოს; იზოლირებული **Vision LLM** ამოწმებს დეფექტს, Guard აკონტროლებს `25 ₾` ლიმიტს და თანხა ბრუნდება **2-of-3 Multisig Escrow**-დან ან ბანკის სენდბოქსით.

---

### 3. გაშვება და ტესტები
```bash
git clone https://github.com/n1s/1nabiji.git
cd 1nabiji
cp .env.example .env
uv sync --all-groups
PYTHONPATH=backend:contracts CLIENT_UI_DIR=./frontend uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Only sandbox credentials are used. `.env` is git-ignored — never commit keys.

## 12. Trade-offs and limitations

- Modular monolith chosen for speed and demo reliability. Modules can be split into services later.
- The family approval step is a web page (not a native app) to keep the MVP small. Biometric/passkey confirmation is a planned upgrade.
- The store is a mock. A real deployment needs a merchant partnership or official API.
- The scraped catalog can become stale, so checkout re-validates price and stock.
- Georgian speech recognition may struggle with dialect, noise, and numbers, so read-back confirmation is required.
- Voice is weak authentication. Money movement relies on mandates and family approval, not on the caller's voice.
- Call transcripts are sensitive. Users must be informed and consent.
  **Retention: not implemented** — nothing persists transcripts today, so the
  policy is still open.

## 13. Roadmap

Done since the first draft: browser voice (STT + Georgian TTS), password-gated
deployment, mandate editing in place, biometric enforcement above the auto limit,
Telegram approval channel, bilingual replies (ka/en).

Still open:

- Real phone (SIP) integration — voice is browser-only today
- Passkey / native family approval instead of the demo biometric flow
- Transcript persistence + retention policy (currently nothing is stored)
- Delivery inspection and automatic dispute packages
- Official merchant integration

## 14. Team

See the GAIA 2026 submission.

## 15. Client apps

Neither client lives in this repository. Each is a whole Native Shell (TSX)
project with its own history, tags and release folder, and they talk to this
backend only through its documented routes, with `family:<password>` as HTTP
Basic:

| app | package | who uses it | repository | releases |
|---|---|---|---|---|
| `1nabiji-nsh` | `ge.nabiji.client` | the principal (the daughter): limits, categories, shops, approvals with the system biometric prompt, cards, wallet | [`n1s/1nabiji-nsh`](https://github.com/n1s/1nabiji-nsh) | [folder](https://drive.google.com/drive/folders/1fiMA_rcPcn93HxZD828nDt2lQBZLaxqG) |
| `1nabiji-babu` | `ge.nabiji.babu` | the parent (granny): Georgian voice chat with the agent, one button | [`n1s/1nabiji-babu`](https://github.com/n1s/1nabiji-babu) | [folder](https://drive.google.com/drive/folders/1BKxQT3HCVTEtZnCusIRyg3i096OM5I5S) |

**`https://dev.heybatumi.com` is their default server**, built into each app's
`src/state/store.ts`: a fresh install needs only the guard's password, typed in
Settings and kept on the device — never in a client repository. The address is a
setting too, for a phone pointed at another deployment. Both hold no business
rules: the guard decides, and a client renders the Georgian reason it gave and
posts what the family decided. A client never sees a card number — the card
record is a mask and an expiry.

Routes a client reads: `GET /guard/mandates?limit=1` (newest first — the
client's way back to the active mandate without a cached id), `GET /guard/hitl`,
`GET /guard/mandates/{id}`, `GET /payment/cards`, `GET /payment/history`,
`GET /wolt/venues`, `GET /api/policy/audit`, `GET /solana/wallet/status`,
`GET /solana/delegate/check`. Writes: `POST /guard/mandates`,
`POST /guard/hitl/{id}/decide` (with `biometric_verified`, which is the device's
answer, not a server proof), `DELETE /payment/cards/{rec_id}`.

Three things the clients hit that this backend should settle:

- `GET /wolt/venues` returns venues for 2 merchants while a mandate may allow 5,
  so the shop screen can only show what the endpoint knows.
- `hitl_decision` audit rows carry the HITL id as their subject on approve but
  the cart id on deny.
- One family can hold several mandates at once (`POST /guard/mandates` creates a new one on
  every edit, and `/policy/evaluate-and-execute` creates its own), and
  "newest first" means most recently *updated*. An `active` flag on the mandate
  would remove the guesswork.

## 16. License

Not decided — see the repository owner.

---

- **ტესტები (`111+` ტესტი, მათ შორის `9/9 Red-Team`):** `CLIENT_UI_DIR=./frontend uv run pytest -v`
- **მხოლოდ Devnet და Sandbox** — რეალური ფული და Mainnet არ გამოიყენება.
