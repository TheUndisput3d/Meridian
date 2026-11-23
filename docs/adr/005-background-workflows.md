# ADR-005: Background workflows without new infrastructure

- Status: accepted
- Date: 2026-11-23

## Context

M4 adds work that happens without a chat message: finding meeting times, watching for replies to
emails that offered times, preparing the booking when someone picks one, and a daily brief. The
stack is Postgres, one API process, one worker and the MCP hub, on a 6 GB laptop. Celery beat, Redis
or a cron container would add memory and moving parts.

## Decisions

**Slot finding is code, not a model.** `calendar.find_slots` reads the owner's and the attendees'
busy times through free/busy and computes free slots in the owner's timezone. It keeps a 10-minute
buffer, stays within the requested hours, skips weekends unless asked, never offers the past and
spreads suggestions across days. Wall-clock times are built per day, so DST days still start at
09:00. Models are poor at date arithmetic; this is the step where a wrong answer is most costly.
Google clients expose `clock()`, so the simulated demo world and the tests share one notion of "now".

**The scheduler is a table.** Each worker ticks every 30 seconds. For each schedule, it computes the
current period (a 2-minute bucket, or the local date after the brief time) and inserts
`(name, period)` into `schedule_runs` with `ON CONFLICT DO NOTHING`. Only the insert that succeeds
enqueues the job, in the same transaction. Each period runs once however many workers there are. It
survives restarts and needs no leader election.

**Replies are found by watching threads, not by syncing the mailbox.** The plan proposed polling
Gmail `history.list` into a local message index. Watching only the threads Meridian is waiting on
(`get_thread` through the Gmail MCP server every 2 minutes) needs no new scope, no index to keep
consistent and no extra storage, and it works the same against FakeGoogle. The Inbox screen already
reads live through MCP. A synced index is deferred until a feature needs fast local search or triage.

**An email awaits a reply when it is offering times.** `await_reply` is a host option on
`gmail.send_email`. The host adds it to the schema the agents see and never sends it to the server.
It is also set by default when the email goes to someone the calendar agent found free times with in
the same run, since that email is offering those times. The slots travel in the proposal's context.
When the email is sent, the executor records a follow-up in the same transaction.

**Matching a reply to a time is deterministic, and conservative.** Option numbers, ordinals,
weekdays, dates and times are matched against the offered slots, with quoted history removed. A
reply picks a slot only if exactly one slot fits everything it mentions. Refusals ("none of these
work") and vague answers notify the owner and book nothing. A chosen slot becomes an ordinary
`create_event` proposal. It is flagged as prepared from someone else's email, quotes the reply, and
goes through the same approval and execution as any other action.

**Scaffolded plans run in order.** On local models, plan steps now run sequentially, and each step
gets the earlier reports. A live run showed the email step being written before the slots existed.
A local model serves one request at a time anyway, so parallelism bought nothing there. The agentic
strategy keeps parallel delegation.

**The daily brief is a chat turn.** At `DAILY_BRIEF_AT`, the scheduler starts a turn in a new
conversation through the same service as the chat API, then notifies the owner. It is off by default
because in a paid mode it costs a little every day.

## Consequences

- No new services. The worker runs the scheduler and two job loops; Postgres holds all state.
- A reply arrives in Meridian within about two minutes, which is enough for scheduling. Push
  (Gmail watch + Pub/Sub) would need a public endpoint, which a self-hosted app usually lacks.
- The matcher will miss phrasings it does not know ("the earlier one"). It then notifies instead of
  guessing, and the owner books from the card or the chat. An LLM-based matcher can be compared
  against it in the eval harness (M7).
- With a 1.7B local model, the full propose-times flow works but not every time. The mail step
  sometimes writes a vague email or skips the tool. The card lets the owner fix the text before
  sending. Paid modes are expected to do better, which M7 will measure.
