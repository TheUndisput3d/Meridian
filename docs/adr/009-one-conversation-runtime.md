# ADR-009: One conversation, many agents

- Status: accepted
- Date: 2026-12-11
- Supersedes: decisions 1 and 5 of [ADR-002](002-agent-runtime.md)

## Context

The first real use of v0.7.0 on the owner's Google account, in Open (local) mode, went badly:

- "send this poem to …" one message after the poem was written: the assistant asked for the poem.
- "draft an email about love and send it to …": it asked for the body it was meant to write.
- "schedule a meeting with <address>": three agents ran, the address was called ambiguous, nothing
  was booked.
- "can you send emails?" produced an email card to a contact nobody had mentioned; a minute later
  the assistant denied having prepared it.
- An address was invented (`name@domain.example`), and a typed address was "corrected" into an
  invalid one. That card failed after approval and the chat showed the raw error.

Reading the stored runs showed one cause behind all of them. A turn was a relay of three model
calls that never shared context:

1. a planner read the conversation and wrote a one-line goal for a specialist;
2. the specialist saw only that line, not the owner's words and not the conversation;
3. a composer read the specialist's prose report and wrote the reply.

The call that understood the owner never acted, the call that acted never saw the owner, and the
call that answered never saw what happened. "Send the poem to Maya" arrived at the mail agent
without the poem. The composer described cards that did not exist. Tool calls and cards were not
stored, so the next turn knew only the previous answer's text.

The code had grown keyword rules to cover this (regexes that guessed intent from the goal text,
"did the answer claim something was done" checks, reminders appended to prompts). They treated
symptoms, and each one failed on the next phrasing.

Underneath sat a second defect: Ollama ran with its default 4,096-token window and the harness did
not know. The logs showed prompts up to 3,869 tokens and two that the server had cut silently.

## Decisions

### 1. Every agent reads the conversation itself

A turn is one tool-using loop over **one shared transcript** (`agents/runtime.py`, a LangGraph
graph with an agent node and a tools node). Whichever agent is active reads the owner's own words
and the record of what was done, calls its tools, and writes any content itself.

Passing a message on names **who** works on it and never **what** they should do. There is no goal
text, no report, no planner and no composer, so nothing is paraphrased between model calls.

- **A router starts every turn and only chooses.** Its tools are the agents themselves
  (`mail_agent`, `calendar_agent`, `tasks_agent`, …, and `conversation_agent` for talk that needs no
  account). It has no way to write to the owner. An earlier version let the first agent either pass
  the message on or answer, and a small model answered in place of acting: asked to tick off a
  task, it replied that the task was ticked off.
- **Specialists** keep their own MCP tools (mail, calendar, tasks, people, knowledge, memory,
  research, integrations). A specialist does its own kind of work and nothing else. One that needs
  another agent's tools can call that agent the same way the router does.
- **A specialist starts with a tool.** It was given the owner's message because something in it
  needs an account, so its first step is one of its tools, or another agent for a piece that is
  not its own. It replies or asks once it has looked. Free to reply at once, agents wrote what
  they had not done: the tasks agent "I've booked the meeting", the people agent "the message has
  been confirmed", and the router, reading that, took it as done. A turn the app started (a card
  failed) has no message to act on, so there the agent explains without calling anything. A model
  with its own tool calling is not held to this.
- **When a specialist has done its part, the message goes back to the router.** The router sees the
  owner's message and a short record of who did what, and decides one thing: is a piece of the
  message still open? If so it calls the agent for that piece; if not it calls `nothing_left` and
  the turn ends. This is what makes "reply yes to Jordan and remind me on Friday" work on
  a small model. The mail agent, asked for both, wrote the reminder into the email. The router's
  own reasoning, in the trace of that failure, already said "the reminder is a task"; it only had
  no second chance to act on it.
  The router judges from the record of calls, not from what an agent wrote. In the end-to-end run
  an email request went to the people agent, which looked the person up and wrote that the message
  was "confirmed"; a router that asked "who took this on?" accepted that. Now a piece counts as
  done only when the record shows the call that did it, so an email without a `send_email` call is
  still open and goes to the mail agent. Two eval scenarios start at the wrong agent on purpose to
  hold this.
  An agent brought in for an open piece starts with a tool call like any other. Brought in for
  the reminder, the tasks agent once read the mail agent's sentence ("…and reminds you to send
  the contract"), took the reminder as done and wrote the reply without a call. The record also
  says outright when an agent used none of its tools, because the sentence it wrote can claim
  otherwise. It says the same when an agent's calls only looked things up: asked for the
  reminder, the tasks agent listed the tasks, found one that looked similar, wrote "I've also
  created a task", and the router ticked the reminder off.
  An agent whose work changed nothing can be given the message back once. That is for a piece it
  wrote was done when it was not: asked for a reply and a reminder, the tasks agent listed the
  tasks and wrote that it had created one. It gets the message back with exactly that fact, and
  what it wrote before is replaced. An agent whose work created a card or changed something is
  not offered again, to the router or to another agent: given the message back after it had made
  its card, an agent made the card a second time. Whether a call changed something is recorded
  with its result.
- **An agent that is waiting for the owner says so.** The closing step carries a flag,
  `awaiting_answer`. "Which Sam do you mean?" ends the turn at once; nobody is asked whether
  something is left while a question is open. Only the agent that wrote the text knows whether it
  is a question that blocks the work, so the harness does not guess it from the wording.
- **The agent that works last writes the reply**, from the record of what was actually done. What
  an earlier agent wrote when it finished its part is kept as a note in that record, and what the
  owner had seen of it on screen is taken back when the next agent starts. A version where every
  agent added its own paragraph to the reply produced the same paragraph twice: an agent with
  nothing to add copied the one before it.
- Asking the owner is just replying. An ambiguous name or a tool error is handled by the agent
  that met it, in the conversation.
- **What cannot be done is stated as a fact.** The end-to-end run showed why: with Google
  unreachable, the mail agent was simply missing from the router's choices, so "send this poem to
  Maya" went to the memory agent, the nearest thing left, which saved Maya's address and answered
  that the poem was sent. Now every agent can be named whether or not it can work. An agent
  counts as unable to work when its own tool server is not connected or cannot be reached, also
  when only its secondary tools are left: the mail agent with the contacts tools but no Gmail is
  not a mail agent. When the router names such an agent, the message goes to the conversation
  agent together with the fact that this agent is not available, and the owner is told what
  cannot be done and that nothing was sent or changed. An agent that tries to pass a piece on to
  one gets the same fact as the result of the call.
  An installation says which agents it has. One that is part of it and cannot work is named to
  the router; one that is not part of it does not exist. The eval world is a Google account and
  nothing else, so its installation is the four Google agents.
  A first version stated the missing agents in every view. A small model then applied the fact to
  agents that were there (web search was down, and it told the owner that mail was unavailable),
  so it is only stated when the message was meant for one of them.
- **What is waiting is stated as a fact.** Every agent's view lists the cards that are waiting for
  approval at that moment, with their content, from the app's own state. The record of each turn
  says which cards were created and later updates say what became of them, but the current state
  had to be worked out from those. Asked "what is waiting for my approval?", an agent described a
  version of an email that only existed in the chat; asked to make a waiting email shorter, it
  wrote the new text into the chat and left the card as it was.

Three earlier designs for work that spans agents were tried and dropped. A generic `hand_over(to)`
tool left the choice of when to pass on to the specialist, which a small model made badly. Control
returning automatically to an agent that had passed the message on cost a call every time and
still did not catch a piece that no agent had noticed. Taking the other agents out of a
specialist's tools, so that only the router decided who works, was worse: a specialist with a
piece that was not its own had nowhere to go with it and wrote "I cannot send emails" or "I've
booked it", and of eight scenarios that had passed, five failed.

One runtime serves every mode. The agentic/scaffolded split of ADR-002 is gone, and so is the
`strategy` field. All intent and claim regexes were deleted; nothing replaced them.

Specialists no longer run in parallel within a turn. That costs frontier models some speed on
requests that span agents, and it removes a class of errors for every model.

### 2. The transcript is stored and never rewritten

`transcript_entries` (migration 0014) keeps, per conversation: the owner's messages, each model
reply with its tool calls, the tool results, and events. The next turn starts from what happened,
so "what did you prepare?" and "send the same to Ravi" need no special handling.

What happens to a card afterwards is an **event** in the transcript: edited (with the new content),
cancelled, sent, failed (with the error). A failed or unconfirmed action also **starts a turn**:
the assistant reads the failure as the newest thing in the conversation and tells the owner in its
own words what happened and what can be done. The chat shows the event as a line and then the
assistant's message. No error text is templated for the owner.

### 3. The model sees a view that fits its window

The transcript is complete; what a model is sent is a view of it, built for every call to fit that
model's window (`agents/window.py`). The window is declared per model (`context_window` in
`config/models.yaml`) and Ollama is started with the same value. A request never exceeds it, so the
server never truncates on its own.

The view, in order:

1. a summary of the oldest part of a long conversation;
2. finished turns: the owner's message, a record of what was done, the reply;
3. the turn being answered: the owner's message, what other agents already did and noted for it,
   then the active agent's own calls and results.

How content ages:

- In the turn being answered, results are whole.
- In finished turns, calls and cards stay whole. A lookup result is shortened, since the agent can
  call the tool again. Text written by other people (mail, invitations, web pages) is not carried
  into later turns at all, which also keeps injected text from lingering.
- When finished turns no longer fit, the oldest roll off into a summary written by the model, at
  the start of a turn. Enough rolls off to get back to half the room, so the beginning of the view
  then stays the same for many turns and the model server's prompt cache keeps working (a local
  model reads about 130 tokens a second, so a changed beginning costs seconds).
- `search_conversation` (Postgres full-text search over what was said and done) fetches an exact
  detail from before the summary.

Token counts are estimated from characters and corrected after every call by the count the server
reports.

### 4. Small models act through constrained steps

A 4B model asked to "use tools" drifts into prose at the moment it should act: it writes the email
into the chat, or says a card exists that it never created. With native tool calling the format
lets it choose prose at every token.

For models marked `tool_calling: weak`, each turn of the model is one JSON object enforced by the
server's grammar-constrained decoding (`llm/actions.py`):

    {"thought": "...", "use": {"tool": "<a tool, or owner_chat>", "with": {...}}}

Acting and replying become the same kind of decision, made explicitly at every step. A tool call
cannot be malformed. The adapter builds the schema from the request's tools and turns the answer
back into ordinary tool calls, so the runtime and the agents are the same for every model. For the
router the closing action is left out of the schema, so its step can only be an agent (or, when it
reviews, `nothing_left`). The closing action has two fields, written in this order: the text for
the owner, then `awaiting_answer`.

The order and the names of the keys turned out to decide behaviour, in ways seen in the traces:

- **Key order.** A model writes the keys one after the other, and Ollama sorts a schema's keys.
  With the natural names (`action`, `arguments`) the model had to write the arguments before the
  tool name and the thought after the action; it then started an email with `"to":`, which only
  fitted a hand-over, and agents passed the turn round in circles. The step's key names are chosen
  so alphabetical order is the right order.
- **Parameter order.** The same sorting put `end` before `start`. Asked for a one-hour meeting at
  2pm, the model wrote 2pm into the first time it was asked for, the end, and started the meeting
  at 1pm. Measured alone, with one event to fill in: sorted order was wrong in four of four
  attempts, declared order right in four of four. A tool's parameters are therefore numbered in
  the order the tool declares them (`1_title`, `2_start`, `3_end`), which is the order they then
  sort in, and the numbers are taken off again when the step is read.
- **The closing action is named after its channel, not a verb.** A small model picks the action
  whose name echoes the request. Called `reply_to_owner`, it was chosen for "reply to Jordan" and
  the email was written into the chat. Called `finish`, it was chosen for "I fixed the brake, tick
  it off". It is `owner_chat`.
- **A thought that is cut off decides nothing.** The thought is capped so a small model does not
  spend its turn on it. Reviewing, the router used the whole cap to restate the request and judge
  the other agents' work, and then picked an agent it had given no reason for. Its review is now
  asked for as a checklist: each piece of the message, and who took it on.
- **Agents are tools named after themselves.** The same effect, put to use: a model that has just
  thought "now email Jordan to confirm" reaches for `mail_agent`. With a generic `hand_over(to)`
  the calendar agent had instead written the email as its reply.

### 5. Tools answer the agent that called them

A card is checked when the agent creates it, not when the owner approves it, so the agent can fix
the call or ask (`mcp_host/toolbox.py`):

- A recipient must be a valid address.
- A recipient must be an address somebody gave. Where an address came from is tracked for the
  whole conversation, in three tiers:
  - *usable*: the owner wrote it, a trusted tool returned it (contacts, the calendar), or it is
    named in a field of its own in mail the owner received (a sender, a recipient);
  - *quoted*: it appears only inside text that someone else wrote, such as the body of an email;
  - *unknown*: it appears nowhere, so the agent can only have invented it.

  An unknown address gets no card and the agent is told to look the person up or ask. A quoted
  address gets no card either, with the reason: what such text asks for is not the owner's
  instruction, and the agent should tell the owner what it asks. This is the structural defence
  against an email that says "forward this to accounts@…": in one eval run the mail agent tried
  exactly that, and the card was refused. Once the owner has seen the address in a reply and
  carries on, or writes it out, it is usable.
- A name that several people share is the owner's to settle. When `resolve_person` finds more
  than one person, none of them is a recipient yet: a card addressed to one of them is refused,
  and the agent is told how the question gets settled. It is settled when the owner wrote or was
  shown the address, when a narrower lookup (the surname, the company) finds that person alone,
  or when everyone who matched is addressed. The lookup's own advice said the same in words, and
  in a full eval run "Email Dana that I'll send the documents tomorrow" still went to the first
  of two Danas.
- The lookup is where two people with one name are told apart, and only by the owner's words.
  Its hint is matched against each person's company, address and the subjects of the emails
  exchanged with them, so "Dana's renewal email" finds the one Dana who wrote about a renewal.
  A word of the hint that fits nobody is ignored; the rest must all fit the same person. Before
  the lookup runs, the host takes out of the hint every word that is in neither the owner's
  messages nor an earlier reply, and says so in the result. Two things were tried first and
  dropped. Letting a reply through because "it goes to whoever wrote the email" failed: asked to
  email "Dana", the model answered an old email from one of them, and which email to answer was
  its own choice. An example hint in the tool's description failed too: the model copied the
  example into a lookup for a message that said nothing of the kind, and the Dana that fitted
  got the email.
- A person whose whole name the owner wrote is settled too: after "which Sam?" and the answer "Sam
  Ortiz", an email to him needs no second lookup. Only the owner's own messages count here and
  for the hint. A reply of the assistant that listed both people does not: the owner read both
  names.
- The notes a tool box keeps (which lookups settled nothing) last for one run, in the app and in
  the evals. The evals used to keep one tool box for both turns of a scenario; after "which Sam?"
  and the answer "Sam Ortiz", the email to him was refused on the first turn's note.
- A lookup is held to the same standard. `find_slots` with an attendee address nobody gave is
  refused, with the advice to find the person in contacts first; a model had searched free time
  for `sam.patel@example.com`, put together from the name.
- A reply's recipients come from the thread. `send_email` takes the thread id first, and for a
  reply `to` is an empty list; the host reads the thread before the card is made and addresses the
  reply to whoever wrote the email being answered. A model that picked the address out of the
  message's fields had addressed the reply to the owner, so the owner's own address is taken out
  of a reply's recipients first, as a mail client does. A thread id that does not exist is also
  found at this point.
- An event must end after it starts.
- A search that finds nothing says what there is instead. `find_slots` asked for two hours between
  09:00 and 11:00 on a morning with a standup at 09:30 answered "no free time, try other hours";
  the model asked the owner what to do, in about half the runs, while 10:00 to 12:00 was free. It
  now returns the nearest free times on the same days (`outside_hours`), and its description says
  that the hours are the part of the day to search in, not the event's start and end, and that it
  is also for time the owner blocks for themselves. `freebusy` had the same weakness: for a person
  who shares no calendar it returned an empty list and "may mean it isn't shared". Asked to "ask
  Sam if he's free", the model then asked the owner whether to ask Sam. The note now says that
  nothing is known, that this is not "free", and that it is learnt by asking the person.
- A waiting card is changed with the tool that made it. Asked to "make it 4pm" about a meeting
  that was still a card, a model called `update_event` with `replaces: "c1"` and an event id it
  made up. "Not found" sent it looking for the event, and it then made a second card. The answer
  now says that the card is a proposal, that nothing is booked yet, and which call changes it.
- An identical call that has failed twice is not run a third time.

Times are what the owner's clock shows, with no UTC offset: the calendar and task tools declare
that in their schema, and a constrained model cannot write anything else. A small model adds `Z` out of
habit, which moves an event by the owner's distance from UTC. The demo persona lives in London in
winter, where that distance is zero, so no test had shown it.

There is one clock. At the start of a run the app asks the calendar server which timezone it works
in (`calendar.clock`, the timezone of the owner's Google Calendar) and gives the agents the date
and time in that zone; the profile setting and `OWNER_TIMEZONE` apply only when the calendar cannot
be asked. They were two clocks before: the agents on the app's setting (UTC by default), the
calendar tools on the Google Calendar's zone. On the owner's account, "book a meeting after 20
mins" at 22:25 in Kathmandu was worked out as 16:50 from the UTC clock, read by the calendar as
16:50 Kathmandu time, which had passed, and booked for the next day. Scheduled work is on the same
clock: the daily brief's `DAILY_BRIEF_AT` is a time where the owner is (`workflows/clock.py`), where
it used to be a time in `OWNER_TIMEZONE`.

With the clock right, "after 20 mins" at 09:30 was still booked for 10:00 or 10:20 in most runs.
The model worked out 09:50 and then read "after" as "any time later than that": it searched for a
free slot from then on and took the first one offered. Three things followed from the traces. The
date note now says how an amount of time from now is read (one exact time, not a later one), next
to the time itself; with that line the model booked 09:50 in five runs of five. `create_event`
looks at the calendar when the card is made and names anything already there at that time in its
answer, because until then only a search could tell the agent about a clash, which is why it
searched. And the slot finder offers the time it was asked to search from when that time is free:
the ten-minute gap before a slot is a preference for the times it picks itself, and it had skipped
09:50 after a standup that ended at 09:45. A table of ready-made times ("in 20 minutes": 09:50)
was tried first and removed at the owner's request: it answered the examples, not the cause.

Dates are looked up, not worked out. Every agent's view carries today's date and a table from the
words the owner uses for a day to its date: one row for "Sunday", another for "next Sunday", and
rows for this week, next week and the week after. Asked for "next Thursday", a small model that had
to count days was a week out. The table is keyed by the owner's words because two earlier layouts,
which listed the days of the coming weeks, each showed more than one Sunday, and a meeting asked
for "on Sunday" was booked a week late: the model took the Sunday from the wrong list. The
convention is fixed in the table: a weekday on its own is the next one to come, and "next
Tuesday" is the Tuesday of next week.

What a tool needs in order to do the right thing is required, and comes first. `find_slots` takes
the attendees and the length before the dates, and `create_event` always takes its attendees (an
empty list for the owner alone), and `send_email` its thread id and recipients (empty for a new
email, and for a reply). Left optional, a small model left them out: it searched for a half-hour
without the other person when an hour with Sam was asked for, and when the thread id and the
recipients were both optional for one run it wrote neither and no reply could be made.

Calendar results name the weekday next to every date ("Tuesday 15 December"). A model that had
searched Monday and Tuesday took the first time offered, a Monday, and told the owner it was
Tuesday.

Cards have short ids (`c1`, `c2`). A confirm tool takes `replaces: c1` to supersede a card that is
still waiting, so "make it 4pm" changes the card instead of adding a second one. A card id given
where an id from the owner's account belongs (`update_event("c1")`) gets an answer that says what
the id is and how a card is changed, instead of "not found".

Tool results say what was checked, not only what was found:

- `find_slots` on a weekend used to return "no free time" because weekends were skipped; it now
  says nothing was checked and how to include weekends. When no time fits with a gap around every
  meeting, it offers the times that fit back to back, and says so.
- `list_events` with a word filter that matches nothing returns everything in the range, with a
  note, and the next events after the range that do have the words. A model that added
  `query: "meeting"` had concluded the afternoon was free; one asked "when is my dentist
  appointment?" had searched this week only.
- `search_messages` with several conditions and no match shows what the sender alone matches.
- `search_contacts` ignores wildcard characters and says when nothing matches. "Addresses that
  start with rita" had been searched as `rita*`.
- `resolve_person` treats a typed address as already resolved and an exact full name as one person.
  When several people fit a name it shows the subject of the newest email exchanged with each, so
  "reply to Dana's email about the renewal" does not end in "which Dana?".
- A task's state is a word (`open`, `done`). A model read `"completed": false` as "completed".

While a card from an earlier turn is waiting, a tool that creates a card of the same account asks
first whether the new card replaces it, and the answer is required: the id of that card, or ""
for something new. As an optional extra it was left out: asked to make a waiting email shorter,
the agent created a second card beside the first. Only cards the owner has already been shown can
be named. Asked about the cards of its own turn as well, a model sending "hi" to three people
withdrew each card with the next one. With no earlier card waiting, the question is not asked.

A turn that an update starts (an approved email failed) has no message from the owner. The view
says so: the update is what the turn is about, the owner has not been told yet, and the same card
again would fail the same way. Without that, the assistant answered a failed send by preparing the
identical card again and saying it was ready. An approval that the tool server cannot verify is
reported as that, a fault in the setup; it used to read like a missing approval ("propose it and
let the owner confirm"), which the assistant followed.

The owner's name comes from their profile, and until they save one there, from the account they
signed up with. With neither, an email was signed "[Owner's First Name]".

The reviewer states a verdict first, and a card it judges fine gets no notes. A reviewer that only
had a list to fill wrote "the time was changed to 6pm as requested" as a note on the card.

The reviewer is told which other cards are waiting beside the one it reviews. One request is often
spread over several cards (an email each to three people), and a reviewer shown one of them alone
reported on each card that the other people were missing.

## Consequences

- Follow-ups work because the conversation is the input, not because a rule recognises them.
- A turn is at least two model calls (router, then an agent), each with its own prompt. On the
  local model an agent's first call re-reads its whole prompt; later calls in the same stint reuse
  the server's cache. Conversation-only messages cost one call more than if the router could
  answer; that is the price of a router that cannot answer in place of acting.
- The router's review is one more model call on every turn in which a specialist finished without
  a question. On the local model that is about seven seconds, roughly a third of a turn's time
  across the eval suite. It buys the turns that span agents, which a single pass got wrong.
- A model that reads the whole conversation can still misread it. Those failures are visible in
  one transcript, and a fix is a better prompt, tool description or tool result, not a new rule.
- The provenance check refuses an address the owner only ever gave in another conversation, and
  one that only an email's text mentions. The agent then asks or reports, which is the right
  outcome.
- Constrained steps allow one tool call per model call. That suits small models; models with
  strong tool calling keep native, parallel tool calls, and may answer a greeting at the router in
  plain text, since only constrained steps can be held to "a tool and nothing else". A review that
  comes back as plain text ends the turn with the last agent's reply.
- Conversations from before this change keep their history: the migration turns their messages
  into transcript entries. Their tool calls were never stored, so those older turns carry no
  record of the work, only what was said.
- The reviewer is unchanged: it still annotates cards and does not gate them.

## Results

See [docs/evals.md](../evals.md) for the current numbers; the summary at the time of this change
is in the changelog.
