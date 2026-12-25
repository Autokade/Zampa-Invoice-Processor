# Invoice process map

Written 25 December 2026. **Chinmay accepted these rules and edge cases.** The app is built and online.

## The main idea

**AI reads the invoice. Fixed rules make the decision.**

Invoices come in many layouts, so AI is good at reading them. But a payment decision must give the same answer every time and be easy to explain, so it is made by ordinary code with written rules.

## What comes in

1. The invoice PDF, clean or scanned. The user uploads it.
2. Vendor list: name, GSTIN (tax number), bank account, approved or not.
3. Purchase orders: PO number, vendor, items, quantities, prices before tax, open or closed.
4. Past invoices: what has already been billed against each order.

## What comes out

| Decision | Meaning |
|---|---|
| **Approve** | Every check passed. Ready to pay |
| **Needs review** | A person must look. The tool says what is wrong and what to do next |
| **Reject** | Must not be paid as it stands, for example an exact duplicate |

Every decision shows its reasons, the numbers compared, and the result of each check.

## The stages

These are also the stages the live run view will show.

| # | Stage | What happens | If there is a problem |
|---|---|---|---|
| 1 | Receive | Check that the file is a readable PDF | Stop and ask for a new file |
| 2 | Read | AI pulls out vendor, GSTIN, invoice number, date, PO number, items, tax, total and bank account. Anything missing stays blank; it must never guess | Go on, with the gaps marked |
| 3 | Check the reading | Are the key fields there? Do items + tax = total? | Needs review |
| 4 | Find the vendor | Match by GSTIN, then name. Check that the vendor is approved and the bank account is the one on file | Needs review |
| 5 | Check for duplicates | Compare with past invoices from this vendor | Reject or Needs review |
| 6 | Find the order | Use the PO number. If there is none, look for this vendor's open orders that fit | Needs review, with the likely order suggested |
| 7 | Compare with the order | Check items, quantities and prices against what is **still left to bill** | Needs review |
| 8 | Decide | Use the strictest result from all the checks and write the reasons | |
| 9 | Save | Store the result for the dashboard. If approved, reduce what is left on the order | |

An unreadable file or an exact duplicate stops the run early. Otherwise all the checks run, so the reviewer sees every problem at once.

## Rules

1. **Tolerance:** an order may be overbilled by up to 1% or ₹1,000, whichever is smaller. This applies to the order's running total, not to each invoice, so small extras cannot add up. Prices that are higher than ordered use the same limit, so a part-delivery at the wrong price is caught too.
2. **Quantity:** no tolerance. Billing for more units than are left always needs review.
3. **Billing less than the order** is fine. It is treated as a part-delivery and the rest stays open.
4. **Tax:** compare amounts before tax, because orders are stored before tax. Check the tax sum separately.
5. **Exact duplicate:** same vendor and same invoice number, ignoring spaces, dashes and leading zeros. Reject.
6. **Possible duplicate:** different number, but same vendor, order, date and amount. Needs review. The same amount alone is not enough, because monthly bills often repeat.
7. **Missing invoice number, date or total:** needs review. Never fill it in by guessing.
8. **Missing PO number:** suggest the best order, but a person confirms it.
9. **Bank account differs from the one on file:** always needs review, even if everything else matches.

## Worked example: the normal case

PO-1042 is for 100 chairs at ₹2,000 each: ₹2,00,000 before tax.

The invoice bills 100 chairs: ₹2,00,000 + 18% GST of ₹36,000 = ₹2,36,000. The vendor is approved, the invoice is new and the bank account matches. **Approve.**

## Edge cases

**1. The split order that goes over.** Three invoices arrive for PO-1043, which is also for 100 chairs at ₹2,000 each.

| Invoice | Chairs | Before tax | Total billed so far | Decision |
|---|---|---|---|---|
| A | 60 | ₹1,20,000 | ₹1,20,000 | Approve |
| B | 30 | ₹60,000 | ₹1,80,000 | Approve |
| C | 20 | ₹40,000 | ₹2,20,000 | Needs review: 10 chairs and ₹20,000 over |

Invoice C looks fine alone. Only the history shows the problem.

**2. No PO number, and one bundled line.** The invoice says only "Office furniture as agreed" and a total. The tax is already inside the total, so the tool must take it out before comparing: ₹1,84,080 becomes ₹1,56,000.

Two open orders from this vendor fit. PO-1051 (₹1,56,000) matches exactly, and PO-1053 (₹1,55,000) is within tolerance. The tool ranks PO-1051 first and explains why. A person confirms. An older order for the same amount, PO-1031, is ignored because it is closed.

**3. The duplicate in disguise.** An invoice that was already approved comes back as a scan, with its number written `INV 42` instead of `INV-0042`. The order still has room for it (20 of 40 units billed), so checking the balance alone would pay it twice. The duplicate check catches it. **Reject.**

**4. Changed bank details.** `INV-0057` bills the 20 docking stations still left on PO-1061. The vendor, tax number, order, quantity and price all match, but the bank account is not the one on file. This is a common type of payment fraud. **Needs review.**

The phone number on this invoice is different too, because a fraudster wants the checker to call them. So the tool says to call the number already on file, not the one on the invoice.

## Assumptions

- All amounts are in rupees and the vendors are Indian.
- Each invoice belongs to one order.
- We compare the invoice with the order only. We do not check whether the goods arrived; a real company often would.
- If an invoice gives no quantities, the items cannot be checked, so a person looks at it, even when the order number is right.
- A rejected invoice does not block its number, so a vendor can send a corrected one.
- Vendors do not reuse invoice numbers. A vendor who restarts numbering each year would need the year checked too.
- Only approved invoices count as billed. If a person approves a held invoice, the order balance is checked again first.
- The tool recommends payment. It never moves money.
- Everyone shares one password, so the app does not record who reviewed an invoice. A real one must.
- Invoices are uploaded by hand. In real life they would arrive by email.

## Decisions made

1. **Tolerance:** 1% or ₹1,000, whichever is smaller. It limits overpayment, at the cost of some extra manual checks.
2. **Missing PO number:** a person always confirms, even if only one order fits. A wrong guess could pay against the wrong order.
3. **Edge cases:** build 1 to 3 first. Add 4 only if they work well. They did, so 4 was added.

## Tools

| Part | Choice |
|---|---|
| Reads the invoice | Gemini 3.5 Flash-Lite, free tier. Gemini 3.6 Flash is the backup |
| App and rules | Python with FastAPI, and a simple web page |
| Saves past runs | Neon Postgres, free plan |
| Hosting | Render, free plan |

## When a person decides

- Only an invoice that needs review can be approved or rejected by a person, and only once.
- Before approving, the app checks the invoice again with today's records and lists the problems that are still there. The person must confirm.
- A person cannot approve an unknown vendor, an unknown amount or an invoice without an order.
- The app keeps both answers: what the checks said and what the person decided.
- Invoices are checked and saved one at a time, so two copies sent together cannot both be approved.
- The checks take milliseconds. The app waits 0.4 seconds after each stage so people can follow it. The times shown leave that wait out.

## Trusting what the AI reads

- The AI is told to copy only what is printed. In testing it still worked out one amount that was not on the invoice.
- So code checks it: if the PDF has text, any amount or number the AI gives that is not in that text is removed. A missing value then goes to a person.
- A scan has no text to check against. There, the check that the sums add up is the main protection.
- Gemini 3.8 Flash was the first choice, but in testing it took 87 seconds for one invoice and then more than 55. Flash-Lite usually took 2 to 13 seconds and read all seven correctly.

## Test data

All of it is made up. `python scripts/make_test_data.py` creates it again after `pip install -r requirements-dev.txt`.

- `data/vendors.csv`: approved vendors, plus one that is not approved
- `data/purchase_orders.csv` and `data/po_lines.csv`: the orders and their items
- `data/invoices/`: eight invoice PDFs, run in number order
- `data/expected_results.json`: the right answer for each invoice, used to test the app
