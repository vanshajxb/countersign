# Countersign

**Live app: https://countersign-ac2k.onrender.com** (the first load can take up to a minute if it has been idle)

Takes a vendor invoice (PDF or photo) and decides: approve, hold for review, return to vendor, or reject. Every reason is shown, and the values behind it are marked on the page.

**AI reads. Rules decide.** Gemini copies fields off the invoice. It never sees the orders, the policy or the decision. Everything after reading is plain, tested code.

## How it works

| Step | What happens | If something is wrong |
|---|---|---|
| 1. Open the file | Detect a digital PDF or a scan, and recognise text | Unreadable: return to vendor |
| 2. Read the invoice | Gemini returns the fields as JSON | Slow or failing: the next model joins in and the first answer wins. After 12 seconds, the built-in reader takes over |
| 3. Check the reading | Find each key value on the page, then check the arithmetic | Read again with a second model, then ask a person |
| 4. Identify the vendor | Tax ID first, then name | Unknown: hold |
| 5. Find the purchase order | Printed number, or a score on amount, description and date | Two close fits, or a closed or unknown number: pause, ask, then resume |
| 6. Run the payment checks | Reading, arithmetic, tax, vendor, dates, duplicate, order balance, unit price, bank account, sign-off | Each one names its rule |
| 7. Decide | Reject, then return, then hold. Approve only if nothing is flagged | |
| 8. Prepare the next step | Payment entry, vendor reply or call script | Nothing is sent or paid automatically |

The Policy page puts past invoices back through the same `decide()` function under a different limit, to show what would change before anyone adopts it.

## Put it online (Render, free plan)

1. Create an empty GitHub repository, then from this folder:
   ```
   git init && git add . && git commit -m "Countersign"
   git branch -M main
   git remote add origin https://github.com/YOUR-NAME/countersign.git
   git push -u origin main
   ```
2. In Render, choose **New > Blueprint** and pick the repository. It reads `render.yaml`.
3. Paste your Gemini key when it asks for `GEMINI_API_KEY`. Never put the key in the code.
4. Open the link and click **Check connection** at the bottom left.

The free plan sleeps after 15 minutes without visitors and takes about a minute to wake. Files are lost when it sleeps, so the sample history is rebuilt on the next visit. A free uptime monitor calling `/api/health` every 10 minutes keeps it awake.

## Run it on your computer

Needs Python 3.13 and [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html).
```
pip install -r requirements.txt
GEMINI_API_KEY=your-key python -m uvicorn app.main:app --port 8000
```
Tests: `pip install pytest && python -m pytest tests`

| Setting | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | none | Without it, the built-in reader is used |
| `GEMINI_MODELS` | `gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.8-flash` | Started in this order |
| `AI_HEDGE_SECONDS`, `AI_LIMIT_SECONDS` | `3.5`, `12` | When a second model joins in, and when the built-in reader takes over |
| `STAGE_PACE_SECONDS` | `0.45` | Shortest time each step stays on screen, so people can follow. The time shown beside a step is the real one |
| `MAX_PARALLEL_RUNS` | `3` | Invoices processed at once |

## Assumptions

- The buyer is a fictional company in Maharashtra, using INR and GST. All vendors, orders and history are made up.
- Tolerance is 2% of the order or ₹5,000, whichever is lower. Above ₹5,00,000 including tax, a manager signs.
- Tolerance applies to the whole order, not to each part-bill. Once an order is used up, it allows nothing more.
- An invoice cannot be dated in the future or before its order. A monthly bill must name one month that has begun.
- There are no goods receipts, so invoices are matched to orders only (a two-way match).
- Each visitor gets a private copy of the data. Running a sample again replaces its earlier run, so it starts clean.

## Known limits

- The built-in reader knows common labels and handles the samples. Unusual layouts need Gemini.
- Text recognition for the two sample scans is stored with the app because it is slow on a small server. New scans are read live.
- A policy replay uses the order balance as it was at the time. It does not work out knock-on effects on later invoices.
- Approving a changed bank account does not update the vendor record. In real use, a second person should do that.
