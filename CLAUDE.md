# Arctic Express Hackathon: working rules

This repo is our entry for the **NS27 Arctic Express Hackathon**, Ground Hack on **Thu 3 December 2026** at
Startup Sauna (Puumiehenkuja 5, Espoo). The top 40 hackers go on to the train hack to Lapland (4–6 December).
These notes are for everyone who works here, people and coding agents alike. **All times are Helsinki time (EET).**

Read next: [`docs/event.md`](docs/event.md) (everything from the event page), then the two required tools,
[`docs/creem.md`](docs/creem.md) and [`docs/keenable.md`](docs/keenable.md). Candidate ideas: [`docs/ideas.md`](docs/ideas.md).

## Today's deadlines
| When | What |
|---|---|
| 09:30 | Dev starts |
| **18:00** | **Submission deadline**: a 2-minute demo video on YouTube (mandatory), a short description, and the link to this repo, **public** |
| 18:15 | Round 1: 6 rooms of 8 teams, **3 minutes each**: pitch and demo 1:30 (live or from the recording), then Q&A 1:30. The top 2 of each room go to the final |
| 20:00 | Final: 12 finalists on stage, **2:30, not a second more**. Be ready to plug in when called |
| 21:00 | The top 40 are announced |

Working backwards: feature freeze ~16:15, record the video during dinner (16:30–17:30), submit by 17:45.
The jury scores the live presentation, not the video, but no video means no submission.

## How the main track is judged (this decides the top 40)
100 points, five criteria of 20 each:
- **Technical execution**: does it work, is the code solid?
- **CREEM + Keenable integration**: are *both* tools central to the product? Both are mandatory.
- **Business logic**: would someone pay for it, and does the pricing make sense?
- **Creativity**: how original is the idea?
- **Demo**: does it run?

Sales and traction earn nothing today. The sponsor challenges (boat, Verda) are judged separately and don't
count toward the top 40; one project can enter them too (see [`docs/event.md`](docs/event.md)).

## Rules that disqualify
- **Build entirely during the event. No prior commits to the repo.** Everything here was written on 3 December,
  from the Ground Hack onwards; the git history is the evidence, so commit early and often.
- Open-source libraries, APIs and pre-trained models are allowed **if credited** (list them in the README).
- Use partner and sponsor APIs within their terms of service. Never use data without consent.

## How we work
- `main` always runs the demo. Small commits; don't leave `main` broken.
- **Secrets go in `.env`, never in a commit**: this repo goes public for judging. `.env.example` lists the
  variables. That includes the CREEM sandbox's `claimToken`: whoever has it can take the store.
- Keep `README.md` current: it is the draft of the submission (name, punchline, what it does, how CREEM and
  Keenable are used, who pays and how much, how to run it, the video link).
- The demo must run from a fresh clone by following the README, and should survive the venue Wi-Fi dropping:
  have the recorded video ready as the fallback for round 1.
- Vendor docs for agents: `scripts/fetch-docs.sh` pulls CREEM's and Keenable's full LLM docs into
  `vendor-docs/` (gitignored). Grep them before guessing an endpoint.
- Event promo codes and API keys stay out of this repo.
