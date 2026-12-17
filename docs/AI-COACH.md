# AI Coach (optional, bring your own key) — issue #5

Project12 works fully without AI. The AI Coach is an opt-in extra. It is separate from the web release and off unless the
server sets `P12_COACH_ENABLED=1`. The same coaching context and proposal rules serve the external MCP route (#6).

## What the member does

1. **Profile → AI Coach.** Paste an OpenAI API key and, optionally, a model. The key is saved encrypted. After that the
   page shows only its last four characters.
2. **Choose what the coach may see:**
   - plan and results (required);
   - session notes (optional);
   - sleep and resting heart rate from the companion (optional).
   Email, safety answers and account details are never sent.
3. **Ask.** Type a question, or leave it empty for a weekly review. The page says what will be shared, and the answer
   lists what was shared.
4. **Keep or dismiss the answer.** Kept answers appear under "Kept answers" and in the export, if the member ticks
   "AI Coach".
5. **Apply or decline a suggested change.** Nothing changes until the member presses Apply.

Removing the key closes any open coach proposals. "Delete AI Coach data" removes the key, the sharing choices, the kept
answers and the proposals. Account deletion removes everything.

## Rules the code enforces (not the prompt)

- **AI proposes; code applies.** `coach/proposals.py` accepts only these operations:
  - `shorten` (`planner.shorten`);
  - `postpone` (`planner.postpone`, which keeps rest days);
  - `swap` to an approved alternative that the member's equipment and gentle-start setting allow;
  - `accept_suggestion`, for an open **reduce** or **restart** suggestion only.

  No operation can raise sets, reps or seconds, resume a paused plan, or touch a started, past or closed session, or
  another member's session.
- **When a whole proposal is refused:**
  - the plan is paused;
  - `plan_version` is not current;
  - it has no valid operations, or more than 5;
  - it mixes `accept_suggestion` with anything else.

  Individual bad operations are dropped and listed under "Left out".
- **Apply re-checks everything** under the member's profile lock, then applies all of it or none of it. A proposal that
  no longer fits is marked "No longer applies". The same idempotency key returns the same proposal.
- **Notes are data.** The context says so, and the validator does not depend on the model obeying it.

## Provider call

- There is one attempt per question, with no retries, so a retry can never bill the member twice. A double click or
  refresh sends nothing extra, because the request id is claimed in the cache first.
- The request goes to `https://api.openai.com/v1/chat/completions`. It uses:
  - `response_format: json_schema` (strict);
  - `max_completion_tokens: 1500`;
  - `store: false`.

  The default model is `gpt-5.4-mini` (`P12_COACH_MODEL`). These parameters were checked against the official
  openai-python 3.72.0 package.
- Errors are classified from OpenAI's documented error codes into a plain message: key rejected, no credit, rate limited,
  model unavailable, timeout, unreachable, or unreadable answer. The provider's message is never shown, logged or stored.
- Rate limits:
  - 6 questions per 10 minutes, and 30 per day;
  - 10 key actions per 15 minutes.

## Server setup (when the owner enables it)

```
P12_COACH_ENABLED=1
P12_COACH_SECRET=<32 random bytes, base64>   # e.g. python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
```

The secret lives only in the env file. If it is lost, every saved key becomes unreadable, and members simply add their
key again. Changing it has the same effect. The server must be able to reach `api.openai.com`.

## Verified / not verified

- Verified offline with a fake transport:
  - `tests/test_coach.py`: 24 tests;
  - `tests/e2e/test_coach_browser.py`: real Chromium, key → consent → ask → apply.
- **Not verified:** a live OpenAI call. No real key is used in development, and this sandbox cannot reach
  `api.openai.com`. The first live check is the owner pressing "Check key" with their own key after deployment.
