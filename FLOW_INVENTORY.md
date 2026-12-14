# Safe Campaign Dialler API — Flow Inventory v1

## 0. What we are building
A business uploads a contact list and explicitly starts a campaign.
The system simulates calls only when the number, time, available
call slots, and available prepaid seconds all allow it.

Actors:
- Customer: the business using the API.
- Workspace: that business's account and the boundary for its data,
  call limit, prepaid balance, and demo do-not-call list.
- Lead: a person the business wants to call.
- Fake dialler: a backend simulator. It never sends real calls or SMS.
- Attempt: one try to call one lead. A lead may have several attempts.

Required by RANA AI: upload, start, fake dialler, 9 a.m.–9 p.m. IST,
do-not-call, workspace concurrency cap, retries, idempotency keys,
protection against concurrent overspending, and race tests.

Demo choices, not company requirements:
- Use CSV with a phone column. Use synthetic contacts only.
- Calling window is 09:00 inclusive to 21:00 exclusive, Asia/Kolkata.
  This controls when a call starts. A call started before closing
  may finish normally; document that assumption in the README.
- Track credit in whole seconds. Set a configurable maximum duration
  per attempt. The simulator must enforce it. Use 60 seconds for
  the race demo, not as a claim about real calls.
- Retry confirmed temporary failures only, with a delay and at most
  3 total attempts per lead. Busy/no answer are terminal for this demo.
- Seed two workspaces, their balances, limits, and a few blocked numbers.
  No UI, real provider, payment system, or top-up endpoint required.

## F1. Upload — "Who do I want to call?"
1. Identify the customer's workspace from trusted demo credentials.
2. Validate the CSV: require a phone column, reject empty input,
   invalid numbers and files larger than a documented demo limit.
3. Normalize numbers to one format before checking duplicates.
   Collapse repeats within the same CSV into one lead. In this demo,
   reject a CSV with invalid rows and report the row numbers; save
   nothing so the customer can fix and retry without partial imports.
4. Save a draft campaign and report accepted and duplicate counts.
   Uploading never starts calls or spends credit.

## F2. Start — "Yes, run this campaign"
1. Only the owning workspace can start it. Require an Idempotency-Key.
2. Same workspace + key + same request → return the original start result.
   Same workspace + key + different campaign/request → 409 Conflict.
3. A different key must not schedule the same campaign a second time.
   Concurrent Start requests must obey both rules.
4. Start means "accepted for processing," not "called." Starting after
   hours is allowed; the campaign waits until calling opens.

## F3. Decide — "Can this particular call start now?"
Re-evaluate these rules for each new attempt, not just at upload:
1. Is the campaign started and the lead ready, not already in flight
   or finished? If retrying, has the retry delay elapsed?
2. Is the number on this workspace's do-not-call list?
   If yes, mark it skipped. Even a number added after upload or
   before a retry must be skipped. It uses no slot or credit.
3. Is it inside the IST window? If not, defer until the next opening.
4. Does the workspace have a free call slot? Count calls across
   all its campaigns. If the cap is 2 and two are active, wait.
   This is not a fixed pause between calls.
5. Can the workspace cover the maximum billable seconds for an attempt?
   If not, show "waiting for credit" and do not dial. Reconsider when
   credit is released or replenished; don't spin in a tight loop.
6. Claim the lead, hold one slot, and set aside those seconds together.
   No fake call may start unless all three succeeded. Two workers must
   never claim the same lead or both take the last slot or last credit.
7. Check the clock and current blocked status at dispatch, immediately
   before starting the simulated call. If either rule now blocks the
   call, release the hold and slot without billing; skip or defer.

## F4. Simulate one attempt
1. Pass a stable attempt ID to the fake dialler.
2. Make the result controllable for demos and tests: success with a
   known duration, temporary failure before connecting, terminal
   outcome such as no answer, or timeout with an unknown result.
3. Repeating delivery of the same attempt ID must not create another
   simulated call. An unknown result is NOT permission to redial.

## F5. Finish, charge, or retry
- Success: charge actual simulated billable seconds up to the enforced
  maximum. Return unused held seconds and release the slot.
- Confirmed failure before connecting: charge zero in this demo and
  release the slot and all held seconds. Retry only temporary failures,
  after the delay and while attempts remain. A genuine new attempt gets
  a new ID and goes through the same eligibility checks.
- Timeout with unknown outcome: keep it pending. Look up or retry
  delivery of the SAME attempt ID if the simulator supports it. Don't
  immediately refund, charge twice, free the slot, or start a new call.
- Duplicate completion or retry of settlement: no second charge,
  refund, slot release, or retry job.
- Restart with a reservation but no confirmed outcome: don't lose the
  record or blindly redial. If reconciliation isn't implemented,
  show it as unresolved and document the limitation.

## F6. Show what happened
The campaign status must distinguish draft, queued/running, waiting
(e.g. outside hours, no slot, or insufficient credit), and finished.
A finished campaign may include completed, skipped, and failed leads.
Report counts, skip/wait reasons, simulated seconds and credit usage
enough to verify the demo in Swagger. Never expose another workspace's
campaign or leak full phone numbers into logs.

## Acceptance checks
A01 Valid upload → draft only, no dial or debit.
A02 Empty, malformed or oversized CSV → no partial campaign.
A03 Same number in different formats → one normalized lead.
A04 Number blocked before dispatch, including before retry → no call.
A05 08:59 blocked; 09:00 allowed; 20:59 allowed; 21:00 blocked.
A06 Two Start requests with same key → one campaign start;
    same key with different campaign → conflict;
    different keys racing → still one start.
A07 Two workers + two free slots + only 60 seconds → only one
    60-second reservation; available seconds never go below zero.
A08 Two workers + plenty of credit + one free slot → only one start,
    even across two campaigns in the same workspace.
A09 Two workers target the same lead → only one attempt claims it.
A10 Reserve 60, finish in 45 → charge 45, return 15, free one slot.
    Send completion twice → totals stay unchanged.
A11 Temporary failure → delayed retry; stop at the limit.
    Permanent failure → no retry. Unknown outcome → same attempt ID.
A12 Workspace B cannot read or start Workspace A's campaign; B has its
    own independent balance and call limit.

For the race checks, use two independent database connections against
the same test database. Release both workers together and assert the
final database state and number of fake calls, not just HTTP responses.