<a href="https://livekit.io/">
  <img src="./.github/assets/livekit-mark.png" alt="LiveKit logo" width="100" height="100">
</a>

# Intake agent: architecture overview

A phone intake agent for home-visit health companies, built with
[LiveKit Agents for Python](https://github.com/livekit/agents) and
[LiveKit Cloud](https://cloud.livekit.io/).

**Contents**

1. [Overview](#1-overview)
2. [Agents](#2-agents)
   - [Demographics](#21-demographics-agent)
   - [Insurance](#22-insurance-agent)
   - [Risk Stratification](#23-risk-stratification-agent)
   - [Scheduling](#24-scheduling-agent)
   - [Ending the call](#25-ending-the-call-closing-and-transfer)
3. [Tests](#3-tests)
4. [Installation and running](#4-installation-and-running)

---

## 1. Overview

### What the system does

A caller phones a home-visit company. The agent takes them through one intake call:

1. **Demographics**: who is calling, who the patient is, phone, address, date of birth and legal sex.
2. **Insurance**: the insurance company and member ID, or that the caller will pay themselves.
3. **Risk Stratification**: what is wrong today, then a short scored screening.
4. **Scheduling**: offers visit windows and books one.
5. **Closing**: says goodbye and hangs up.

Anything that cannot continue (out of the service area, a high screening score, a
backend failure, a request for a person, a safety concern) goes to one place, the
**Transfer** agent, which explains briefly and ends the call. Transfer is a stub today:
it does not yet perform a real SIP transfer.

Each stage is its own LiveKit `Agent`. A stage hands off by returning the next agent
from a tool, so each LLM request carries only that stage's instructions and tools.
The backends (save demographics, save insurance, submit assessment, book a window)
are mocks.

### System architecture

```mermaid
flowchart TD
    Caller(["Caller, by phone or console"])

    subgraph Entry["Entrypoint: src/agent.py"]
        Resolve["Resolve the company<br/>shared/company_resolver.py"]
        State["Build CallState<br/>shared/state.py"]
        Session["AgentSession<br/>STT, LLM, TTS, turn detector,<br/>noise cancellation"]
        Listeners["Listeners from shared/review.py<br/>caller turns, silence, call timer"]
    end

    subgraph Chain["Intake agents, all extend BaseIntakeAgent"]
        Demo["DemographicsAgent"]
        Ins["InsuranceAgent"]
        Risk["RiskStratificationAgent"]
        Sched["SchedulingAgent"]
    end

    Closing["ClosingAgent<br/>goodbye, hang up"]
    Transfer["TransferAgent<br/>explain, hang up"]
    Config[("config/<br/>companies, defaults,<br/>phone numbers")]
    Mocks[("Mock backends<br/>*/mock_service.py")]

    Caller --> Session
    Config --> Resolve --> State --> Session
    Listeners --- Session
    Session --> Demo
    Demo -- "saved" --> Ins
    Ins -- "saved" --> Risk
    Risk -- "score under threshold" --> Sched
    Sched -- "finish_call" --> Closing
    Demo -. "cannot continue" .-> Transfer
    Ins -. "cannot continue" .-> Transfer
    Risk -. "cannot continue" .-> Transfer
    Sched -. "cannot continue" .-> Transfer
    Chain --> Mocks
```

| Piece | Where | Notes |
|---|---|---|
| LLM | `LLM_MODEL` in `src/agent.py` | `google/gemma-4-31b-it` through LiveKit Inference |
| STT, TTS, voice | `voice` block in each `company.json` | Chosen per company |
| Turn detection | `src/agent.py` | `inference.TurnDetector()`, preemptive generation on |
| Noise cancellation | `src/agent.py` | ai-coustics audio enhancement on the input |

### One call, end to end

```mermaid
sequenceDiagram
    actor Caller
    participant D as Demographics
    participant I as Insurance
    participant R as Risk Stratification
    participant S as Scheduling
    participant C as Closing
    participant T as Transfer

    Caller->>D: call connects
    D->>Caller: verbatim disclaimer, then questions
    Note over D: read back, caller agrees, save
    D->>I: handoff with a summary of the call so far
    I->>Caller: insurance questions
    Note over I: read back, caller agrees, save
    I->>R: handoff with a summary
    R->>Caller: symptoms, then screening questions
    alt score under the company threshold
        R->>S: handoff with a summary
        S->>Caller: offers visit windows
        Note over S: caller agrees, window booked
        S->>C: finish_call
        C->>Caller: goodbye, call ends
    else score at or over the threshold
        R->>T: reason clinical_review
        T->>Caller: short explanation, call ends
    end
```

A handoff does not pass the transcript. `handoff_context()` in
`src/shared/base_agent.py` gives the next agent a single system message built by
`CallState.summary_for()`, so context stays small and each agent starts from facts
that code recorded.

### Design principle: code owns state, the model owns meaning

The model decides what the caller meant and which tool to call. Code decides
everything that must be true.

- **One result shape.** Every tool returns `result(...)` or `refuse(...)` from
  `src/shared/tool_result.py`: `ok`, `recorded`, `missing`, `next_action`, `data`,
  `error`. `next_action` is one of a fixed list (`ask_missing`, `read_back`,
  `await_confirmation`, `save`, `ask_again`, `offer_choices`, `ask_question`,
  `continue`, `wait`, `use_own_tool`) and tells the model what to do next.
- **One decorator.** Every tool wears `@intake_tool`, which logs the call, turns an
  exception into a transfer with `backend_error`, resets the no-progress counter on
  success, and performs any exit that was requested while the tool was running.
- **Read-backs need a later turn.** `review.stamp_review()` stores a fingerprint of the
  value and the caller turn it was read back on. `review.is_approved()` is true only
  if the value is unchanged and the caller has spoken since. A save tool refuses with
  `not_reviewed` otherwise, so the model cannot read back and save in one turn.
- **Ids come from code.** An insurer or symptom id is accepted only if a search tool
  returned it on this call (`CallState.lookup_ids`). A window can be booked only if
  `find_windows` offered it on an earlier caller turn.
- **Limits live in one place.** `src/shared/review.py` holds them:

  | Limit | Value | What happens |
  |---|---|---|
  | A value fails validation | 3 times | Transfer, `unable_to_collect` |
  | Caller cannot provide a required field | 2 times | Transfer, `unable_to_collect` |
  | Insurer search with no match | 2 times | Transfer, `insurer_not_found` |
  | Corrected read-back of one item | 4th is refused | Transfer, `unable_to_collect` |
  | `find_windows` before a booking | 5 calls | Transfer, `no_availability` |
  | Holds per agent | 3, each 90 seconds | Further requests fall back to the silence rule |
  | Silence | 10 seconds, 3 check-ins | Exit, `no_response` |
  | Caller turns with no progress | nudge at 4, exit after 6 | Exit, `unable_to_collect` |
  | Call length | 30 minutes | Exit, `unable_to_collect` |

  An exit from a limit goes to Transfer before a booking and to Closing after one.
- **Safety is scripted.** `src/shared/safety.py` builds two tools from company config,
  `report_safety_concern` and `report_red_flag`. The model only picks the category.
  Code then speaks the configured script word for word, records the outcome and ends
  the call.

### Shared building blocks

| Module | What it holds |
|---|---|
| `src/shared/base_agent.py` | `BaseIntakeAgent`, `handoff_context()`, and the shared tools listed below |
| `src/shared/state.py` | `CallState`: one section per agent, the outcome, notes, follow-ups and bookkeeping |
| `src/shared/tool_result.py` | `result`, `refuse`, `intake_tool`, `run_tool` |
| `src/shared/review.py` | Read-back reviews, attempt limits, holds, silence, the call timer, exits |
| `src/shared/safety.py` | The two safety tools and their scripted handling |
| `src/shared/persona.py` | The persona shared by every agent and the shared tool descriptions |
| `src/shared/company_config.py` | Loads and validates everything under `config/` |
| `src/shared/company_resolver.py` | Picks the company for a call |
| `src/shared/call_control.py` | `end_call()`: shut the session down and delete the room |
| `src/shared/mock_base.py` | Mock plumbing: delay, 5-second timeout, forced failure, logging |

Shared tools on every intake agent (`BaseIntakeAgent`):

| Tool | Purpose |
|---|---|
| `request_human` | Caller asked for a person or for Spanish, or the call is going nowhere. Transfers. |
| `caller_declined` | Caller refuses to give something. Transfers with `declined`. |
| `caller_cannot_provide` | Caller does not know a field. Gives a hint once, transfers the second time. |
| `caller_needs_a_moment` | Starts a 90-second hold. |
| `note_caller_needs` | Remembers a need such as `speak_slowly`. |
| `note_for_later` | Caller mentioned something a later agent collects. Stored in `carry_forward`. |
| `note_correction_request` | Caller wants to change something an earlier agent saved. Stored in `follow_ups` for the team. |
| `report_safety_concern`, `report_red_flag` | The safety tools above. |

### Configuration

Everything company-specific is data, loaded and validated once when the worker starts.

```
config/
  phone_numbers.json            dialed number -> company id, plus the default company
  defaults/                     insurers, symptoms, screening questions, red flags, offboarding
  companies/<company_id>/
    company.json                name, voice, greeting, service area, minimum age, risk threshold, closing
    schedule.json               visit windows for today and tomorrow, with capacity
    offboarding.json            safety categories and their scripts
```

Two companies are included: `harborview` (the default) and `maple_ridge`.

The company for a call is resolved in this order: job metadata, the `COMPANY_ID`
environment variable, the dialed number, then the default. An unknown id or number
falls back to the default and is logged.

### Repository layout

```
src/
  agent.py                      entrypoint: company, state, session, first agent
  agents/
    demographics/               agent.py, tools.py, prompts.py, validation.py, mock_service.py
    insurance/                  agent.py, tools.py, prompts.py, matcher.py, mock_service.py
    risk_stratification/        agent.py, tools.py, prompts.py, symptom_matcher.py, scoring.py, mock_service.py
    scheduling/                 agent.py, tools.py, prompts.py, slots.py, bookings.py, mock_service.py
    closing/                    agent.py, prompts.py
    transfer/                   agent.py, prompts.py
    scratch.py                  throwaway agent, still used by tests/agent/test_shared_tools.py
    not_built.py                placeholder agent from earlier stages
  shared/                       see "Shared building blocks"
config/                         see "Configuration"
tests/
  pure/                         no LLM
  agent/                        real LLM
  evals/                        a full call graded by LLM judges
  seeds/                        saved call states
```

Each intake agent follows the same file pattern: `agent.py` is the class and its
wiring, `tools.py` is a mixin with the tool methods, `prompts.py` holds the
instructions and tool descriptions, and the remaining files are pure Python helpers.

Some docstrings refer to sections of an `architecture.md`. That file is not in this
repository.

---

## 2. Agents

### 2.1 Demographics agent

**Purpose.** Opens the call, then collects and saves who the patient is and where they live.

**Files.** `src/agents/demographics/`

**On entry.** Speaks the company's disclaimer word for word from config (and the
Spanish offer if enabled), then lets the model open the conversation.

**State it owns.** `CallState.demographics`: caller role, relationship and name,
patient name, phone, text consent, address, date of birth, legal sex, `saved`.

| Tool | What code does | Result |
|---|---|---|
| `record_caller` | Records whether the caller is the patient. If so, clears relationship and caller name. | `ask_missing` or `read_back` |
| `record_patient_name` | Rejects an empty name. | `ask_missing` or `read_back` |
| `record_phone` | Normalizes to ten digits. Records text consent. | `ask_missing`, `read_back`, or refusal `invalid_phone` |
| `record_address` | Validates state and ZIP before writing anything. | `ask_missing`, `read_back`, or refusal `invalid_state` / `invalid_zip` |
| `record_identity` | Parses the date of birth and rejects a future or unreal date. | `ask_missing`, `read_back`, or refusal |
| `review_details` | Stamps phone, address and date of birth for read-back. | `await_confirmation` with the values to read, or `save` |
| `confirm_and_save` | Requires every item approved on a later turn, checks minimum age, calls the backend. | Handoff |

Every argument is optional, so one tool call can record whatever the caller gave in
one sentence. A tool validates all of its arguments before writing any of them.

```mermaid
flowchart LR
    subgraph Agent["DemographicsAgent"]
        Prompt["prompts.py<br/>instructions, tool descriptions, hints"]
        Tools["DemographicsTools mixin<br/>tools.py"]
        Base["BaseIntakeAgent<br/>shared and safety tools"]
    end
    Validation["validation.py<br/>phone, state, ZIP, date of birth, age"]
    Review["shared/review.py<br/>read-back stamps, attempt limits"]
    Mock["mock_service.py<br/>save_demographics, service-area rule"]
    State[("CallState.demographics")]
    Next["InsuranceAgent"]
    Transfer["TransferAgent"]

    Tools --> Validation
    Tools --> Review
    Tools --> State
    Tools --> Mock
    Tools -- "completed" --> Next
    Tools -. "out_of_area, age_not_supported,<br/>unable_to_collect, backend_error" .-> Transfer
```

```mermaid
sequenceDiagram
    actor Caller
    participant LLM as Demographics LLM
    participant Tools as DemographicsTools
    participant State as CallState
    participant Mock as Mock backend
    participant Next as InsuranceAgent
    participant T as TransferAgent

    LLM->>Caller: verbatim disclaimer, then the first question
    loop until nothing is missing
        Caller->>LLM: gives one or more details
        LLM->>Tools: record_caller, record_patient_name, record_phone, record_address, record_identity
        Tools->>State: validate, then write
        Tools-->>LLM: recorded, missing, next_action
    end
    LLM->>Tools: review_details
    Tools->>State: stamp phone, address, date of birth
    Tools-->>LLM: read_back values, await_confirmation
    LLM->>Caller: reads the details back
    Caller->>LLM: yes, that is correct
    LLM->>Tools: confirm_and_save
    Tools->>State: approved on a later turn? old enough?
    Tools->>Mock: save_demographics
    alt completed
        Mock-->>Tools: completed
        Tools->>Next: handoff with a summary
    else out of the service area
        Mock-->>Tools: out_of_service_area
        Tools->>T: handoff, reason out_of_area
    end
```

If the caller corrects a value after the read-back, its fingerprint changes, the
approval goes stale, and only that item is read back again.

**Exits.**

| To | When |
|---|---|
| Insurance | The backend returns `completed` |
| Transfer `out_of_area` | State or ZIP prefix is outside the company's service area |
| Transfer `age_not_supported` | The patient is under the company's minimum age |
| Transfer `unable_to_collect` | A value failed validation 3 times, or a read-back was corrected too often |
| Transfer `backend_error` | The backend failed |

### 2.2 Insurance agent

**Purpose.** Records the insurance company and member ID, or that the caller is paying themselves.

**Files.** `src/agents/insurance/`

**State it owns.** `CallState.insurance`: `self_pay`, `insurer_id`, `insurer_name`, `member_id`, `saved`.

| Tool | What code does | Result |
|---|---|---|
| `find_insurer` | Searches the company's insurer list with `matcher.find()`, preferring plans in the patient's state. **A single match is recorded by this tool.** A plan type with no carrier is refused with `needs_carrier`. | `ask_missing`, `read_back`, `offer_choices`, or refusal `no_match` |
| `select_insurer` | Chooses among several candidates. Accepts only an id that `find_insurer` returned on this call. Clears the member ID if the insurer changed. | `ask_missing` or `read_back` |
| `record_member_id` | Normalizes the ID. Needs an insurer first. | `ask_missing`, `read_back`, or refusal `invalid_member_id` |
| `record_self_pay` | Records self-pay, clears insurer fields, and **returns the read-back itself**. | `await_confirmation` |
| `review_insurance` | Stamps the coverage for read-back. One fingerprint covers self-pay, insurer and member ID. | `await_confirmation` or `save` |
| `save_insurance` | Requires approval on a later turn, then calls the backend. | Handoff |

Two tools do a second step themselves (`find_insurer` on a single match,
`record_self_pay` returning the read-back). Both were made that way because the
model sometimes skipped the follow-up call and the call stalled.

```mermaid
flowchart LR
    subgraph Agent["InsuranceAgent"]
        Prompt["prompts.py"]
        Tools["InsuranceTools mixin<br/>tools.py"]
        Base["BaseIntakeAgent<br/>shared and safety tools"]
    end
    Matcher["matcher.py<br/>insurer search, member ID normalization"]
    Review["shared/review.py"]
    Mock["mock_service.py<br/>save_insurance"]
    State[("CallState.insurance<br/>CallState.lookup_ids.insurer")]
    Next["RiskStratificationAgent"]
    Transfer["TransferAgent"]

    Tools --> Matcher
    Tools --> Review
    Tools --> State
    Tools --> Mock
    Tools -- "saved" --> Next
    Tools -. "insurer_not_found,<br/>unable_to_collect, backend_error" .-> Transfer
```

```mermaid
sequenceDiagram
    actor Caller
    participant LLM as Insurance LLM
    participant Tools as InsuranceTools
    participant State as CallState
    participant Mock as Mock backend
    participant Next as RiskStratificationAgent

    LLM->>Caller: asks about insurance
    alt caller has insurance
        Caller->>LLM: names the company
        LLM->>Tools: find_insurer
        alt one match
            Tools->>State: record the insurer
            Tools-->>LLM: recorded, missing member_id
        else two or three matches
            Tools-->>LLM: candidates, offer_choices
            LLM->>Caller: which one is on the card?
            Caller->>LLM: picks one
            LLM->>Tools: select_insurer
            Tools->>State: record the insurer
        end
        LLM->>Caller: asks for the member ID
        Caller->>LLM: reads the member ID
        LLM->>Tools: record_member_id
        Tools->>State: normalize and write
        LLM->>Tools: review_insurance
        Tools->>State: stamp the review
        Tools-->>LLM: read_back values, await_confirmation
    else caller pays themselves
        Caller->>LLM: no insurance
        LLM->>Tools: record_self_pay
        Tools->>State: self_pay true, stamp the review
        Tools-->>LLM: read_back values, await_confirmation
    end
    LLM->>Caller: reads the coverage back
    Caller->>LLM: yes
    LLM->>Tools: save_insurance
    Tools->>State: approved on a later turn?
    Tools->>Mock: save_insurance
    Mock-->>Tools: saved
    Tools->>Next: handoff with a summary
```

**Exits.**

| To | When |
|---|---|
| Risk Stratification | The backend returns `saved` |
| Transfer `insurer_not_found` | Two searches in a row found nothing |
| Transfer `unable_to_collect` | The member ID failed validation 3 times, or the read-back was corrected too often |
| Transfer `backend_error` | The backend failed |

### 2.3 Risk Stratification agent

**Purpose.** Finds out what is wrong, asks the screening questions for the main
symptom, scores the answers, and decides whether a visit can be scheduled.

**Files.** `src/agents/risk_stratification/`

**State it owns.** `CallState.risk`: recorded symptoms, the primary symptom, unmatched
words, screening answers, `score`, `disposition`, `submitted`.

| Tool | What code does | Result |
|---|---|---|
| `match_symptom` | Searches the company's symptom list. First miss: refuses and asks for one clarifying question. Second miss: keeps the caller's words for the team and carries on. | `offer_choices`, `continue`, or refusal `no_match` |
| `record_symptom` | Accepts only an id that `match_symptom` returned on this call. Enforces the company's maximum number of symptoms. Can replace an existing entry. | `continue`, or the next question once screening has started |
| `remove_symptom` | Removes one entry and re-chooses the primary if needed. | As above |
| `set_primary_symptom` | The caller says which symptom is the main one. | As above |
| `start_screening` | Picks the primary symptom (highest acuity, earliest on a tie) unless the caller chose one. Writes follow-ups for unmatched words. | `ask_question`, or refusal `nothing_described` |
| `record_screening_answer` | Records `yes`, `no` or `unsure` and recomputes the score from all answers. | `ask_question` or `save` |
| `submit_assessment` | Refuses while a question is pending, then submits and routes on the score. | Handoff |

Scoring (`scoring.py`): `yes` adds the question's weight, `unsure` adds half the
weight rounded up, `no` adds nothing. Questions stop as soon as the score reaches the
company's threshold. If the primary symptom changes after screening has started, the
answers are cleared and the new symptom's questions are asked.

```mermaid
flowchart LR
    subgraph Agent["RiskStratificationAgent"]
        Prompt["prompts.py"]
        Tools["RiskTools mixin<br/>tools.py"]
        Base["BaseIntakeAgent<br/>shared and safety tools"]
    end
    Matcher["symptom_matcher.py<br/>match caller words to symptoms"]
    Scoring["scoring.py<br/>questions, points, primary symptom"]
    Mock["mock_service.py<br/>submit_risk_assessment"]
    State[("CallState.risk<br/>CallState.lookup_ids.symptom<br/>CallState.follow_ups")]
    Next["SchedulingAgent"]
    Transfer["TransferAgent"]

    Tools --> Matcher
    Tools --> Scoring
    Tools --> State
    Tools --> Mock
    Tools -- "score under threshold" --> Next
    Tools -. "clinical_review, symptom_not_supported,<br/>backend_error" .-> Transfer
```

```mermaid
sequenceDiagram
    actor Caller
    participant LLM as Risk LLM
    participant Tools as RiskTools
    participant State as CallState
    participant Mock as Mock backend
    participant Next as SchedulingAgent
    participant T as TransferAgent

    LLM->>Caller: what is going on today?
    loop each symptom the caller describes
        Caller->>LLM: describes a symptom
        LLM->>Tools: match_symptom
        alt candidates found
            Tools-->>LLM: candidates, offer_choices
            LLM->>Tools: record_symptom
            Tools->>State: add the entry
        else no match, first time
            Tools-->>LLM: refusal no_match, ask one clarifying question
        else no match again
            Tools->>State: keep the words for the team
        end
    end
    Caller->>LLM: that is everything
    LLM->>Tools: start_screening
    Tools->>State: choose the primary symptom
    Tools-->>LLM: first question
    loop until no question is left or the threshold is reached
        LLM->>Caller: asks the question
        Caller->>LLM: yes, no or unsure
        LLM->>Tools: record_screening_answer
        Tools->>State: store the answer, recompute the score
        Tools-->>LLM: next question, or save
    end
    LLM->>Tools: submit_assessment
    Tools->>Mock: submit_risk_assessment
    Mock-->>Tools: submitted
    alt score under the threshold
        Tools->>Next: handoff with a summary
    else score at or over the threshold
        Tools->>T: handoff, reason clinical_review
    end
```

**Exits.**

| To | When |
|---|---|
| Scheduling | The assessment was submitted and the score is under the threshold |
| Transfer `clinical_review` | The score is at or over the threshold |
| Transfer `symptom_not_supported` | Screening was started with only unmatched symptoms |
| Transfer `backend_error` | The backend failed |

### 2.4 Scheduling agent

**Purpose.** Offers visit windows, books the one the caller agrees to, and ends the call.

**Files.** `src/agents/scheduling/`

**On entry.** Checks availability in the background before speaking. If nothing is
open it exits to Transfer with `no_availability` without asking the caller anything.

**State it owns.** `CallState.appointment`: offered windows (each stamped with the
caller turn it was offered on), the booked window, the confirmation id, changes used.

| Tool | What code does | Result |
|---|---|---|
| `find_windows` | Filters free windows by day and part of day. Returns at most two that have not been offered yet. | `offer_choices`, or refusal `no_other_windows` |
| `book_window` | Accepts only a window that was offered on an earlier caller turn. Sets the outcome to `booked` only after the backend confirms. | `continue`, or refusal `not_offered` / `not_heard_yet` / `no_longer_available` |
| `change_booking` | Allows one change. Books the new window first and releases the old one only after that succeeds. | `continue`, or refusal `change_limit` |
| `finish_call` | Refuses unless a visit is booked, then hands off to Closing. | Handoff |

The mock backend reads windows from the company's `schedule.json` and keeps bookings
in one JSON file under `MOCK_STATE_DIR`, changed only under a file lock so several
call processes cannot overbook a window. The lock uses `fcntl`, which is not
available on Windows.

After the one allowed change is used, a further request is stored with
`note_correction_request` for the team to follow up, and the booking stands.

```mermaid
flowchart LR
    subgraph Agent["SchedulingAgent"]
        Prompt["prompts.py"]
        Tools["SchedulingTools mixin<br/>tools.py"]
        Base["BaseIntakeAgent<br/>shared and safety tools"]
    end
    Slots["slots.py<br/>windows from schedule.json"]
    Mock["mock_service.py<br/>get_available_windows,<br/>book_window, cancel_window"]
    Bookings[("bookings.py<br/>locked JSON file in MOCK_STATE_DIR")]
    State[("CallState.appointment<br/>CallState.outcome")]
    Closing["ClosingAgent"]
    Transfer["TransferAgent"]

    Tools --> Mock
    Mock --> Slots
    Mock --> Bookings
    Tools --> State
    Tools -- "finish_call" --> Closing
    Tools -. "no_availability, backend_error" .-> Transfer
```

```mermaid
sequenceDiagram
    actor Caller
    participant LLM as Scheduling LLM
    participant Tools as SchedulingTools
    participant State as CallState
    participant Mock as Mock backend
    participant Closing as ClosingAgent

    Note over LLM,Mock: on entry, availability is checked in the background
    LLM->>Caller: asks when they would like the visit
    Caller->>LLM: gives a preference
    LLM->>Tools: find_windows
    Tools->>Mock: get_available_windows
    Mock-->>Tools: free windows
    Tools->>State: stamp the offered windows with this caller turn
    Tools-->>LLM: up to two windows, offer_choices
    LLM->>Caller: offers the windows
    Caller->>LLM: agrees to one
    LLM->>Tools: book_window
    Tools->>State: offered on an earlier turn?
    Tools->>Mock: book_window
    alt booked
        Mock-->>Tools: confirmation id
        Tools->>State: booked window, status booked
        Tools-->>LLM: booked, closing guidance
        LLM->>Caller: confirms the visit
        Caller->>LLM: thanks, goodbye
        LLM->>Tools: finish_call
        Tools->>Closing: handoff
        Closing->>Caller: goodbye, call ends
    else window just taken
        Mock-->>Tools: no_longer_available
        Tools-->>LLM: fresh windows, offer_choices
    end
```

**Exits.**

| To | When |
|---|---|
| Closing | `finish_call` after a booking |
| Transfer `no_availability` | Nothing is open on entry, or 5 searches without a booking |
| Transfer `backend_error` | The backend failed. After a booking, the original booking stands. |

### 2.5 Ending the call: Closing and Transfer

Neither agent has tools, and neither extends `BaseIntakeAgent`.

- **`ClosingAgent`** (`src/agents/closing/`): says the company's goodbye after a booked
  visit and hangs up. It never mentions a transfer.
- **`TransferAgent`** (`src/agents/transfer/`): the single place every transfer lands.
  It sets the status to `transferred` (never overwriting `booked`, `offboarded` or
  `failed`), says one short explanation chosen by the reason in `prompts.py`, and
  hangs up. After a safety script it says nothing more. To add a real SIP transfer,
  replace the body of `_close()`.

Both call `call_control.end_call()`, which shuts the session down and deletes the
room so the phone call ends.

The result of a call is in `CallState.outcome`:

| Field | Values |
|---|---|
| `status` | `in_progress`, `booked`, `transferred`, `offboarded`, `abandoned`, `failed` |
| `ended_by` | `goodbye`, `limit`, `transfer_stub`, `safety`, `caller`, `error` |
| `reason` | A transfer reason such as `out_of_area`, or `None` for a normal booking |

When the session closes, `end_of_call()` in `src/agent.py` logs the final state once.
That log contains patient details and is for development only.

---

## 3. Tests

188 tests in three layers.

| Layer | Folder | Tests | Needs |
|---|---|---|---|
| Pure | `tests/pure/` | 134 | Nothing. No LLM, no credentials. |
| Agent | `tests/agent/` | 53 | LiveKit credentials. Drives the real model. |
| Evals | `tests/evals/` | 1 | LiveKit credentials. A full call graded by LLM judges. |

Tests in `tests/agent/` and `tests/evals/` are skipped when `LIVEKIT_API_KEY` and
`LIVEKIT_API_SECRET` are not set.

### Pure tests

| File | Tests | Covers |
|---|---|---|
| `test_company_config.py` | 22 | Config loads, and each validation rule fails loudly |
| `test_company_resolver.py` | 9 | The order used to pick a company |
| `test_state.py` | 8 | `CallState` round-trips through JSON and summarizes itself for the next agent |
| `test_review.py` | 24 | Read-back reviews, limits, holds, and exits that wait for a running tool |
| `test_safety.py` | 3 | The safety tools built from config |
| `test_transfer_prompts.py` | 17 | What Transfer is told to say for each reason |
| `test_demographics_validation.py` | 18 | Phone, state, ZIP and date-of-birth checks |
| `test_demographics_logic.py` | 7 | What is still missing, and the service-area rule |
| `test_insurance_matcher.py` | 14 | Insurer matching and member-ID normalization |
| `test_risk_scoring.py` | 12 | Symptom matching, question order, points and the primary symptom |

### Agent tests

| File | Tests | Covers |
|---|---|---|
| `test_end_of_call.py` | 4 | The end-of-call log and the error handler (no LLM call) |
| `test_transfer.py` | 4 | Transfer and Closing set the outcome, speak once and end the call |
| `test_shared_tools.py` | 6 | The shared tools on `BaseIntakeAgent`, using `ScratchAgent` |
| `test_safety.py` | 6 | Safety scripts are spoken verbatim; ordinary complaints do not trigger them |
| `test_demographics.py` | 10 | Recording, validation refusals, read-back then save, corrections, each transfer |
| `test_insurance.py` | 11 | Search and selection, self-pay, switching insurer, invented ids, each transfer |
| `test_risk.py` | 10 | Low and high scores, changing the main symptom, unmatched symptoms, backend failure |
| `test_full_call.py` | 2 | A whole call to a booking, and an out-of-area caller stopped at Demographics |

There is no dedicated agent test file for Scheduling. It is exercised by
`test_full_call.py` and the eval.

### Evals

`tests/evals/test_call_quality.py` runs the whole happy path with the scripted caller
and grades the conversation with a `JudgeGroup`: LiveKit's built-in task completion,
tool use, handoff, relevancy and safety judges, plus the custom judges in
`tests/evals/judges.py` (`VerbatimScriptJudge`, `NoSpokenOpinionJudge`).

`NoSpokenOpinionJudge` uses `_LLMJudge`, a private class in `livekit.agents.evals.judge`,
because livekit-agents 1.9.1 has no public judge that takes custom instructions. It
may need updating when the SDK changes.

### Harness

- `tests/conftest.py`: loads `.env.local`, skips agent tests without credentials, and
  provides `judge_llm` (`openai/gpt-4.1-mini`), a separate model used only to judge replies.
- `tests/agent/conftest.py`:
  - `make_state(seed)`: an empty `CallState` or one loaded from `tests/seeds/`
  - `open_session(state)`: a text-mode `AgentSession` with the same turn listener the entrypoint attaches
  - `tool_outputs(result, name)`, `handoff_targets(result)`, `assistant_messages(session)`
  - `wait_closed(session)`: waits for Transfer or Closing to end the call
  - fixtures `ended` (replaces `call_control.end_call`), `nine_am` (fixed clock), and an
    autouse fixture that gives each test its own bookings folder and no mock delay
- `tests/agent/caller.py`: a scripted caller that answers from the current `CallState`,
  used by the full-call test and the eval.
- `tests/seeds/`: `demographics_ready.json`, `after_demographics.json`,
  `after_insurance.json`, `after_risk.json`, `transfer_out_of_area.json`.

Agent tests assert on tool calls, handoffs and final state, not on wording. Where
wording matters, a judge model checks the reply against a stated intent.

### Running the tests

```console
uv run pytest tests/pure -q                      # fast, no credentials
uv run pytest tests/agent -q                     # real model, about two minutes
uv run pytest tests/agent/test_insurance.py -q   # one agent
uv run pytest tests/evals -s                     # the graded full call
```

Agent tests and the eval call a real model, so a result can vary from run to run.
Re-run a single failure before treating it as a regression.

### What is not here

- No `scenarios.yaml` and no simulations workflow. `AGENTS.md` describes them, but
  they have not been added to this project.
- CI (`.github/workflows/ruff.yml`) runs only the ruff lint. No tests run in CI.

---

## 4. Installation and running

### Prerequisites

- Python 3.10 or later (below 3.15)
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- The [LiveKit CLI](https://docs.livekit.io/intro/basics/cli/) (`lk`), version 2.19.0 or later for the agent debugger
  - macOS: `brew install livekit-cli`
  - Linux: `curl -sSL https://get.livekit.io/cli | bash`
  - Windows: `winget install LiveKit.LiveKitCLI`
- A [LiveKit Cloud](https://cloud.livekit.io/) project. The models run through LiveKit Inference.

### Install

```console
uv sync
lk cloud auth
cp .env.example .env.local
```

Fill in `.env.local`:

```
LIVEKIT_URL=
LIVEKIT_API_KEY=
LIVEKIT_API_SECRET=
```

`lk app env -w` can write these values for the linked project.

### Run

| Command | Use |
|---|---|
| `lk agent console` | Talk to the agent in the terminal with your microphone |
| `lk agent console --text` | The same, typing instead of speaking |
| `lk agent dev` | Connect to LiveKit Cloud so a phone call, a frontend or the Agent Console can reach it |
| `lk agent debugger start`, then `say "..."`, then `stop` | One text turn at a time, showing each tool call and handoff |
| `uv run src/agent.py start` | Production |

The agent registers under the name `intake-agent`. For phone calls, point a LiveKit
SIP dispatch rule at that name; the dialed number then selects the company through
`config/phone_numbers.json`. A `Dockerfile` is included for
[deploying to LiveKit Cloud](https://docs.livekit.io/deploy/agents/).

### Environment variables

| Variable | Default | Effect |
|---|---|---|
| `COMPANY_ID` | none | Forces a company, ahead of the dialed number |
| `START_AGENT` | `demographics` | First agent: `demographics`, `insurance`, `risk_stratification`, `scheduling` or `transfer` |
| `SEED_STATE` | none | Path to a JSON call state to start from |
| `MOCK_DELAY` | `0.3` | Seconds each mock backend call waits |
| `MOCK_FAIL` | none | Comma-separated mock call names to force to fail, for example `save_insurance` |
| `MOCK_STATE_DIR` | `.mock_state` | Folder for the mock bookings file |
| `INTAKE_CONFIG_DIR` | `config/` | Use a different config folder |

### Start in the middle of a call

Pair `START_AGENT` with a seed so the earlier stages are already filled in:

```console
START_AGENT=insurance SEED_STATE=tests/seeds/after_demographics.json lk agent console --text
START_AGENT=risk_stratification SEED_STATE=tests/seeds/after_insurance.json lk agent console --text
START_AGENT=scheduling SEED_STATE=tests/seeds/after_risk.json lk agent console --text
```

A seed must be a complete call state, as written by `CallState.to_dict()`.

### Try a failure

```console
MOCK_FAIL=save_demographics lk agent console --text
```

Mock call names: `save_demographics`, `save_insurance`, `submit_risk_assessment`,
`get_available_windows`, `book_window`, `cancel_window`, `offboard_patient`.

### Add a company

1. Copy `config/companies/harborview/` to `config/companies/<new_id>/` and edit the three files.
2. Map its phone number to the id in `config/phone_numbers.json`.
3. Run `uv run pytest tests/pure -q`. Config is validated at start-up, and a broken file stops the worker.

### Formatting

```console
uv run ruff format
uv run ruff check
```

## License

The starter this project was created from is MIT licensed. This repository does not
currently include a `LICENSE` file.
