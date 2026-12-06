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


### 7. Trade-offs, Limitations & Roadmap

- **Modular monolith** chosen for speed and demo reliability; modules can be split into services later.
- **Simulated merchant & catalog:** The store is a hackathon demo backend with a scraped Tbilisi catalog snapshot; checkout re-validates price and stock.
- **Voice is weak authentication:** Money movement relies on signed Ed25519 mandates and family biometric approval, never on caller voice alone.
- **Done:** Browser Georgian voice (STT + ElevenLabs TTS), mandate editing in place, biometric enforcement above auto-limit, Telegram approval channel, Solana Devnet x402 + 2-of-3 Multisig Escrow, Vision defect refunds.
- **Next:** Real phone (SIP) integration, passkey/native family approval, official merchant APIs, transcript retention policy.

### 8. Native Client Apps
- **`1nabiji-babu`** — Native Shell mobile voice app for the senior parent (one-tap Georgian microphone, voice readback, basket confirmation): [n1s/1nabiji-babu](https://github.com/n1s/1nabiji-babu)
- **`1nabiji-nsh`** (`ge.nabiji.client`) — Native Shell mobile app for the principal (limits, categories, shops, approvals with system biometric prompt, cards, wallet): [n1s/1nabiji-nsh](https://github.com/n1s/1nabiji-nsh) · [Releases](https://drive.google.com/drive/folders/1fiMA_rcPcn93HxZD828nDt2lQBZLaxqG)

### 9. Team & License
- **Konstantin Kuzmichev** — System Architecture, Independent Guard (Ed25519 AP2, Dual-LLM Quarantine, SHA-256 Audit), Solana Devnet Rail (`x402 V2`, SPL Delegate/Revoke, 2-of-3 Multisig Escrow), LangGraph Agent & Vision Refunds
- **n1s** — Product & Georgian E-Commerce Context, Merchant Catalog & MCP/UCP, Georgian-First Frontend UI, Voice & Telegram Biometry UX, Deployment & Demo
- **Daniel Mikolajczyk** — Native Mobile Apps ([`1nabiji-babu`](https://github.com/n1s/1nabiji-babu) & [`1nabiji-nsh`](https://github.com/n1s/1nabiji-nsh)), Mobile UX & Client Integration

**License:** MIT

---

<a id="georgian"></a>
## ქართული (Georgian)

### 1. პრობლემა და მიზნობრივი მომხმარებელი
- საქართველოში ბევრი ხანდაზმული ადამიანი თავისუფლად საუბრობს ქართულად ხმით, მაგრამ უჭირს რთული სასურსათო აპლიკაციების, ონლაინ კალათისა და ბარათით გადახდის გავლა.
- AI აგენტზე საბანკო ბარათზე ან საფულეზე პირდაპირი წვდომის მიცემა სარისკოა: პროდუქტის აღწერაში შეიძლება იმალებოდეს **Prompt Injection** შეტევა, დაირღვეს ხარჯვის ლიმიტები, ხოლო ოჯახს არ ჰქონდეს კონტროლი ან მყისიერი გაყინვის მექანიზმი.
- ქართული ონლაინ მაღაზიები ადგილობრივ საბანკო ინფრასტრუქტურას იყენებენ და არ აქვთ აგენტური გადახდის პროტოკოლების (**AP2**, **UCP**, **x402**) მხარდაჭერა.

**მიზნობრივი მომხმარებელი:** შვილი, რომელსაც სურს, რომ მისმა ხანდაზმულმა მშობელმა საქართველოში დამოუკიდებლად, ქართული ხმით შეუკვეთოს პროდუქტები — პროგრამირებადი ფინანსური ლიმიტებით, ბიომეტრიული დადასტურებითა და მყისიერი გაყინვის კონტროლით.

---

### 2. გადაწყვეტის მიმოხილვა
1. **ქართული ხმოვანი და ჩატის შოპინგი (`/`):** მშობელი საუბრობს ქართულად მიკროფონში (ან იყენებს სწრაფ ქართულ ფრაზებს). მეტყველება ითარგმნება ტექსტად რეალურ დროში, ხოლო აგენტი კალათას ბუნებრივ ქართულ ენაზე აჟღერებს **ElevenLabs (`eleven_v4_turbo`)**-ის საშუალებით.
2. **არასანდო LangGraph Dual-LLM აგენტი (`backend/agent/`):** ეძებს პროდუქტებს თბილისის მაღაზიებში (`1,444+` პროდუქტი) **MCP (JSON-RPC 2.0)** და **UCP** პროტოკოლებით, ადარებს ფასებს, სთავაზობს ჩანაცვლებას და აწყობს კალათას. **აგენტი არასდროს აიმპორტებს `payment` მოდულს და არ ფლობს პირად გასაღებებს.**
3. **დამოუკიდებელი Guard და AP2 მანდატები (`backend/guard/`):** დამოუკიდებლად ამოწმებს მაღაზიის კანონიკურ `cart_hash`-ს, ეროვნული ბანკის (NBG) GEL/USD კურსს, ასუფთავებს არასანდო ტექსტებს **Dual-LLM Quarantine**-ით, იცავს ოჯახის მიერ ხელმოწერილ **Ed25519 AP2** მანდატებს და ყოველ მოქმედებას იწერს უცვლელ **SHA-256** აუდიტის ჯაჭვში:
   - ავტო-ლიმიტის ფარგლებში (`<= 40 ₾`): ავტომატური დადასტურება და გადახდა.
   - ლიმიტზე მაღლა (`> 40 ₾`): ჩერდება და ითხოვს ოჯახის დადასტურებას **Telegram Mini App**-ში (**BiometricManager** თითის ანაბეჭდით) ან ოჯახის პანელში (`/family`).
   - აკრძალული კატეგორიები (`alcohol`, `tobacco`), შეცვლილი ჯამები/მანდატები ან Prompt Injection: **იბლოკება და იწერება აუდიტში**.
4. **ორმაგი ანგარიშსწორების სისტემა (`backend/solana_rail/` და `backend/payment/`):**
   - **Solana Devnet (`solana_x402_escrow`):** `HTTP 402 Payment Required` (**x402 V2**) → Guard-ის ერთჯერადი Ed25519 ტოკენი → ატომური SPL `TransferChecked` + `SPL Memo` **2-of-3 SPL Multisig Escrow**-ში → 5-საფეხურიანი Devnet RPC ვერიფიკაცია → `HTTP 200` + ცოცხალი Explorer ბმული.
   - **ქართული ბანკების Sandbox (`tbc_sandbox_gel`):** Flitt (`pay.flitt.com`, სატესტო მერჩანტი `1549901`) და TBC Sandbox იდემპოტენტურობის გასაღებებით, callback-ის ხელახალი გადამოწმებითა და უარყოფილი გადახდების აღდგენით.
5. **შეკვეთის შემდგომი დაბრუნება დეფექტის ფოტოთი (Vision LLM):** თუ მოტანილი პროდუქტი დაზიანებულია, მშობელი ტვირთავს ფოტოს. იზოლირებული **Vision LLM** (`qwen/qwen3.8-27b`) ამოწმებს დეფექტს, Guard აკონტროლებს `25 ₾` დაბრუნების ლიმიტს, და თანხა უსაფრთხოდ ბრუნდება **2-of-3 SPL Multisig Escrow**-დან (`Child + Guard`) ან ლარის სენდბოქსით.

---

### 3. სისტემის არქიტექტურა

MVP აგებულია როგორც **FastAPI მოდულური მონოლითი** (`backend/app/main.py`) მკაცრი დომენური საზღვრებითა და საერთო Pydantic კონტრაქტებით (`contracts/app_contracts/schemas.py`):

```mermaid
flowchart LR
  U[მშობელი: ქართული ხმა / ჩატი] --> AG[Agent: LangGraph Dual-LLM + Vision]
  AG -->|MCP / UCP| ST[Merchant: 1nabiji კატალოგი + x402 V2]
  AG -->|გადახდის მოთხოვნა| PO[Guard / Policy: Ed25519 AP2 + Firewall]
  PO --> MA[(ხელმოწერილი მანდატი + SHA-256 აუდიტი)]
  PO -->|HITL > 40 GEL| AP[ოჯახის პანელი / Telegram ბიომეტრია]
  AP -->|დადასტურება / SPL Revoke| PO
  PO -->|ერთჯერადი Ed25519 ტოკენი| PY[Payment ადაპტერი]
  PY -->|x402 V2 + 2-of-3 Escrow| SOL[Solana Devnet]
  PY -->|სენდბოქს გადახდა და დაბრუნება| GEL[Flitt / TBC Sandbox]
  SOL -->|დადასტურებული TX| PO
  GEL -->|გადამოწმებული callback| PO
```

#### რეპოზიტორიის სტრუქტურა
```text
backend/
  app/                # FastAPI მონოლითი, კონტრაქტების ფასადები, ხმოვანი სერვისი, Telegram ბიომეტრია
  agent/              # LangGraph Dual-LLM დამგეგმავი, QuarantineExtractor, Vision ინსპექტორი, SQLite ისტორია
  guard/              # დამოუკიდებელი Policy & Firewall, Ed25519 AP2 მანდატები, NBG კურსი, SHA-256 აუდიტი
  merchant/           # 1nabiji კატალოგი (Wolt + 2Nabiji), MCP JSON-RPC 2.0, UCP, x402 V2 სერვერი
  payment/            # Zero-bypass გადახდის შემსრულებელი (HTTP 403 Guard ტოკენის გარეშე), Flitt/TBC & x402
  solana_rail/        # იზოლირებული FamilyOwnerWallet vs PaymentDelegateView, SPL Approve/Revoke, 2-of-3 Multisig
contracts/
  app_contracts/      # საერთო Pydantic სქემები ყველა მოდულისა და არხისთვის
frontend/             # ქართულენოვანი მშობლის ჩატი (/), ოჯახის კაბინეტი (/family), Telegram Mini App
client/               # ნატიური Telegram BiometricManager Mini App და კლიენტის უტილიტები
tests/                # Unit, კონტრაქტების, Solana ეტაპები 1–3, Stage 5 მონოლითის და 9/9 Red-Team ტესტები
```

---

### 4. Solana-ს ინტეგრაცია და ცოცხალი Devnet ვერიფიკაცია (Superteam Track)

Solana წარმოადგენს აგენტური პროცესის ძირითად შესრულებისა და კონტროლის შრეს:
- **გასაღებების იზოლაცია (`FamilyOwnerWallet` vs. `PaymentDelegateView`):** ოჯახის მფლობელის Devnet გასაღები (`keys_family/`) მკაცრად იზოლირებულია გადახდის შემსრულებლისგან (`keys_delegate/`), რომელსაც მხოლოდ ლიმიტირებული **SPL Token Delegate** უფლება აქვს.
- **x402 V2 აგენტური გადახდა:** `merchant/` აბრუნებს `HTTP 402`-ს `PAYMENT-REQUIRED` ჰედერით; `payment/` იღებს Guard-ის Ed25519 ავტორიზაციას, ასრულებს ატომურ Devnet `TransferChecked + SPL Memo` ტრანზაქციას და `merchant/` ამოწმებს მას Devnet RPC-ით `HTTP 200`-ის დაბრუნებამდე.
- **ნატიური 2-of-3 SPL Multisig Escrow (`Child + Guard + Merchant`):** მიწოდების დასრულებისას თანხის გათავისუფლებას სჭირდება `Guard + Merchant`; დავის/დეფექტის დაბრუნებას — `Child + Guard`; ერთი გასაღებით (`1-of-3`) მოთხოვნა იბლოკება.
- **მყისიერი On-Chain საგანგებო გაყინვა (`SPL Token Revoke`):** `/family` პანელში **გაყინვა (Freeze)** ღილაკზე ერთი დაჭერით უქმდება დელეგატის უფლება Devnet-ზე და მყისიერად ჩერდება აგენტის ყველა ხარჯვა.

#### ცოცხალი გადამოწმებადი Solana Devnet ბმულები
- **ოჯახის მფლობელის საფულე:** [B9NRzjee5vL8EEVouN863BfKaCdF78Vr5t95Gpr9iYfm](https://explorer.solana.com/address/B9NRzjee5vL8EEVouN863BfKaCdF78Vr5t95Gpr9iYfm?cluster=devnet)
- **ცოცხალი x402 V2 დელეგირებული გადახდა (`TransferChecked + SPL Memo`):** [Explorer TX](https://explorer.solana.com/tx/AF8wXqffXufqfntzBDynWmhDDKd1AzgNxt14WwmkAPFTqHFg1mYHAn8iQw79xueipRxSx3MWzPg9f6H3mqLvH2G?cluster=devnet)
- **ცოცხალი 2-of-3 Multisig Escrow დაბრუნება:** [Explorer TX](https://explorer.solana.com/tx/4sfdHTZ7pP5478p7kQS9eaLB4RweSrYEuUeC48xs4B8Gu7bMXqNKJKK1k5obzagTYxxyDVgKZ3rV3CvtN46rTZPF?cluster=devnet)
- **ცოცხალი SPL Token Delegate Approve:** [Explorer TX](https://explorer.solana.com/tx/1jQkYAzLnq9UcaXYyUmZd5BMbX7yZKRMGMuwSoqK6ugWgUdrN8PUuJv3os66wHZJBpE7XdfEqexFy8d81kJZqkV?cluster=devnet)
- **ცოცხალი 2-of-3 SPL Multisig Escrow ინიციალიზაცია:** [Explorer TX](https://explorer.solana.com/tx/4oYQbCXBeCgiJ2RtUHAiswPbJyARoWZRTGaK3cDf1LHvSuv4eMwQziBWQd8ysDptaiN5dtHHgdc8WzSPweF5cuuq?cluster=devnet)
- **ცოცხალი Devnet USDC შევსება:** [Explorer TX](https://explorer.solana.com/tx/34Sr8i5VNXZKnPvbQ59V9uJy3r7pn77C3W24nqiGCN3czc2L4rgU6vfZbbEYSzjf9ahokq2LdiHEP9ZBNyowpXM?cluster=devnet)

---

### 5. როგორ გამოიყენება AI და რა არის რეალური vs. ტესტი / მოკი

- **შოპინგის დამგეგმავი და Vision დეფექტების ინსპექტორი:** `qwen/qwen3.8-27b` (დინამიკური tool calling MCP/UCP-ზე, ფასების შედარება ქართულად, ჩანაცვლება და ფოტოთი დეფექტის ვერიფიკაცია).
- **კარანტინი და Guard Firewall:** `openai/gpt-oss-20b` + დეტერმინისტული უსაფრთხოების ფენა (ასუფთავებს Prompt Injection-ს დამგეგმავამდე მისვლამდე; აკონტროლებს ლიმიტებს, კატეგორიებსა და `cart_hash`-ს).
- **ქართული ხმა:** რეალური დროის ქართული Speech-to-Text + **ElevenLabs (`eleven_v4_turbo`)** ქართული Text-to-Speech.

| კომპონენტი | სტატუსი |
|---|---|
| თბილისის სასურსათო კატალოგი (`1,444+` პროდუქტი) | **რეალური** თბილისის მაღაზიების მონაცემები (Wolt + 2Nabiji) |
| 1nabiji მაღაზია, შეკვეთები და კურიერი | **სიმულირებული** მერჩანტის ბექენდი (MCP + UCP + x402 V2) |
| Solana გადახდები, SPL Approve/Revoke და 2-of-3 Escrow | **ცოცხალი Solana Devnet** — მხოლოდ სატესტო თანხა, 0 Mainnet |
| ქართული ბანკების გადახდები | **მხოლოდ Sandbox** (Flitt სატესტო მერჩანტი `1549901` + TBC Sandbox + mock) |
| Ed25519 AP2 მანდატები და SHA-256 აუდიტის ჟურნალი | **რეალური** კრიპტოგრაფიული ხელმოწერები და ჰეშ-ჯაჭვი SQLite-ში |
| LangGraph აგენტი, კარანტინი, Vision და ქართული ხმა | **რეალური** მუშა კოდი |
| Telegram HITL დადასტურება (`BiometricManager`) | **რეალური** `aiogram 3` ბოტი და Telegram Mini App |

---

### 6. დაყენება, გაშვება და ტესტები

#### წინაპირობები
- Python `>= 3.11` და [`uv`](https://docs.astral.sh/uv/) (ან `pip`)

```bash
git clone https://github.com/n1s/1nabiji.git
cd 1nabiji
cp .env.example .env
# შეავსეთ .env სატესტო / API გასაღებებით (არასდროს დააკომიტოთ .env)

uv sync --all-groups
PYTHONPATH=backend:contracts CLIENT_UI_DIR=./frontend uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- **მშობლის შოპინგისა და ხმოვანი UI:** `http://127.0.0.1:8000/`
- **ოჯახის კაბინეტი (ორმაგი ბალანსი GEL/USDC + SOL, ლიმიტები, დადასტურებები, აუდიტი, Freeze):** `http://127.0.0.1:8000/family`
- **Telegram ბიომეტრიული Mini App:** `http://127.0.0.1:8000/api/channels/telegram/biometry`
- **API დოკუმენტაცია:** `http://127.0.0.1:8000/docs`

#### ტესტების გაშვება
```bash
CLIENT_UI_DIR=./frontend uv run pytest -v
```
- **111+ წარმატებული ავტომატური ტესტი**, მათ შორის **9/9 Red-Team** შეტევების ნაკრები (`tests/redteam/test_redteam_suite.py`).

---


### 7. კომპრომისები, შეზღუდვები და გეგმები

- **მოდულური მონოლითი** არჩეულია სიჩქარისა და დემოს საიმედოობისთვის; მოდულების სერვისებად დაყოფა მარტივად შეიძლება.
- **სიმულირებული მერჩანტი:** მაღაზია არის ჰაკათონის დემო ბექენდი თბილისის კატალოგით; გადახდისას ფასი და მარაგი თავიდან მოწმდება.
- **ხმა სუსტი ავთენტიფიკაციაა:** თანხის გადარიცხვა ეყრდნობა Ed25519 მანდატებსა და ოჯახის ბიომეტრიას, და არა მხოლოდ ხმას.
- **დასრულებულია:** ქართული ხმოვანი STT + ElevenLabs TTS, მანდატების რედაქტირება, ბიომეტრიული დადასტურება, Telegram არხი, Solana Devnet x402 + 2-of-3 Multisig Escrow, Vision ფოტო-დაბრუნება.
- **შემდეგი ნაბიჯები:** რეალური სატელეფონო (SIP) ინტეგრაცია, ოფიციალური მაღაზიების API-ები, ტრანსკრიპტების შენახვის პოლიტიკა.

### 8. ნატიური მობილური აპლიკაციები
- **`1nabiji-babu`** — Native Shell ხმოვანი მობილური აპლიკაცია მშობლისთვის (ერთი ღილაკი ქართული ხმისთვის, კალათის ხმოვანი წაკითხვა და დადასტურება): [n1s/1nabiji-babu](https://github.com/n1s/1nabiji-babu)
- **`1nabiji-nsh`** (`ge.nabiji.client`) — Native Shell მობილური აპლიკაცია ოჯახისთვის (ლიმიტები, კატეგორიები, მაღაზიები, სისტემური ბიომეტრია, ბარათები, საფულე): [n1s/1nabiji-nsh](https://github.com/n1s/1nabiji-nsh) · [Releases](https://drive.google.com/drive/folders/1fiMA_rcPcn93HxZD828nDt2lQBZLaxqG)

### 9. გუნდი და ლიცენზია
- **Konstantin Kuzmichev** — სისტემის არქიტექტურა, დამოუკიდებელი Guard (Ed25519 AP2, Dual-LLM კარანტინი, SHA-256 აუდიტი), Solana Devnet Rail (`x402 V2`, SPL Delegate/Revoke, 2-of-3 Multisig Escrow), LangGraph აგენტი და Vision დაბრუნებები
- **n1s** — პროდუქტი და ქართული E-Commerce კონტექსტი, მერჩანტის კატალოგი და MCP/UCP, ქართულენოვანი Frontend UI, ხმოვანი და Telegram ბიომეტრიის UX, დეპლოი და დემო
- **Daniel Mikolajczyk** — ნატიური მობილური აპლიკაციები ([`1nabiji-babu`](https://github.com/n1s/1nabiji-babu) და [`1nabiji-nsh`](https://github.com/n1s/1nabiji-nsh)), მობილური UX და კლიენტის ინტეგრაცია

**ლიცენზია:** MIT
