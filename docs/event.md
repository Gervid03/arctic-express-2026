# The event, everything from the page

Source: the event page on the Hackiterate platform (iterate.inc/arctic-express-hackathon, Resources tab), saved
on Thu 3 December 2026 at 09:09. The platform's tabs: Home, Pictures, Judges & Mentors, Buzz, Projects,
Resources, **Teams**, Judging Schedule. Promo codes are left out on purpose (this repo goes public): find
them on the Resources tab.

**NS27 Arctic Express Hackathon.** 200 hackers, one day to qualify for the 40 seats on a train to the Arctic
Circle. December 3–6, 2026: the Ground Hack at Startup Sauna, Puumiehenkuja 5, 02150 Espoo, then the Arctic
Express train to Lapland for the top 40.

- **Discord:** discord.gg/yFFDfuJAf (the "intros and team match" channel is for finding teammates)
- **Wi-Fi:** aalto open
- **Teams:** 3 to 4 people (minimum 3). One member creates the team in the platform's **Teams** panel and the
  others join it.

## Schedule (EET, UTC+2)

**Thu 3 Dec, Ground Hack at Startup Sauna**
| Time | |
|---|---|
| 07:30 | Doors open, check-in |
| 08:30 | Ground Hack starts (The Stage) |
| 09:00 | Challenge reveal, sponsor briefs |
| **09:30** | **Dev starts** |
| 10:30 | CREEM workshop |
| 11:00–13:00 | Lunch at Food & Co (A Bloc, Otaniementie 12, 2nd floor) |
| 11:00–16:00 | Cold plunge competition and sauna (Startup Sauna, 3rd floor) |
| 11:30 | Keenable workshop |
| 13:00 | AWS workshop (Design Factory main stage) |
| 14:00 | boat (YC F26) workshop |
| 15:00 | Verda workshop |
| 16:30–17:30 | Dinner |
| **18:00** | **Submission deadline** |
| 18:15 | First-round pitches in the judging rooms |
| 20:00 | Finalists pitch on stage |
| 21:00 | The top 40 announced |
| 22:00 | Coach to the hotel (top 40); the 40 stay at Omena Hotel, Lönnrotinkatu 13, Helsinki |

**Fri 4 Dec, the train hack (top 40):** 07:30 breakfast takeaway from Bär bar cafe (Fredrikinkatu 30) ·
**08:20 the train leaves Helsinki Central Station** (Kaivokatu 1). The full schedule goes to the top 40 only.

**Fri 4 Dec, local tour (everyone else, optional):** sauna and pool 09:00–11:00 (group 1) or 11:00–13:00
(group 2), Hitsaajankatu 14, 00810 · afterhack at Antler 15:00–21:00 (Merimiehenkatu 36 D, Helsinki).

**Sat 5 Dec, Lapland:** schedule to the top 40 only. Photo challenge all day: the best photo and story from
Lapland wins, revealed at the gala dinner.

**Sun 6 Dec:** 17:39 arrive at Helsinki Central. Flights from Helsinki Airport after 20:00 recommended.

Mentors all weekend. Filmed interviews at the Ground Hack and Kaamos Lodge.

## Credits and keys (claim early)
- **Anthropic:** $100 in Claude API credits per participant. Sign in to the Claude Console account that should
  get them, open the offer link on the Resources tab and fill in the form. Active Thu 3 Dec 08:00 → Sun 6 Dec
  23:59. Prize credits: $2,000 (1st), $1,500 (2nd), $1,000 (3rd), in Anthropic API credits.
- **Lovable:** claim the key at the top of the event page, then follow
  community-hackathon-playbook.lovable.app/participant-resources#credits.
- **Framer:** Pro plan free for a year ($360): sign up at framer.com/startups and put "NS27" in the Partner
  field. New Framer users, pre-seed and seed startups only.
- **Verda:** €500 of free compute with the event code (on the Resources tab), applied in the Verda console
  ([how to redeem](https://docs.verda.com/account/billing/how-to-redeem-credits/)).
- **boat:** claim the code at the top of the event page, then boat.dev → Dashboard → Billing → "Redeem code",
  enter the `ARCTIC-` code, sign in and check out: the first month of the $100 plan is free. **Cancel the
  subscription after the hackathon** or it charges next month.

**AWS workshop prerequisites** (13:00, Design Factory main stage): install the Kiro CLI
(`curl -fsSL https://cli.kiro.dev/install | bash`) and Kiro Crew (`curl -fsSL https://download.crew.kiro.dev/cli.sh | sh`),
then run `kiro-cli` and finish the browser login.

## Main track: Keenable × CREEM
One requirement: **every team builds with both CREEM and Keenable.** Beyond that the idea is open. All projects
must be built during the hackathon. **Qualification for the top 40 is based strictly on the main track.**
CREEM's three example ideas (inspiration, not expectations) are in [`ideas.md`](ideas.md).

## Judging
**Submit by 18:00:** a 2-minute demo video (mandatory, on YouTube, link in the submission), a short description
and the link to the **public** GitHub repo. A screen recording of the product is enough. *"You will be assessed
on your actual presentation in front of the jury, not on the video: show what you built."*

**Main track:**
- **Round 1 (18:15):** 6 judging rooms of 8 teams, 3 minutes per team: pitch and demo (1:30), live or from the
  recording, then Q&A (1:30). The top 2 teams of each room go to the final.
- **Final (20:00):** 12 finalists pitch on stage in front of everyone, 2:30, not a second more. Finalists are
  announced one by one: be ready to come on stage and plug in the computer.
- **21:00:** the top 40 are announced.

**Criteria** (100 points, 20 each): technical execution (does it work, is the code solid?) · CREEM + Keenable
integration (are both tools central to the product?) · business logic (would someone pay for it, does the
pricing make sense?) · creativity (how original is the idea?) · demo (does it run?). Sales and traction earn
no extra points at the Ground Hack: you can sell, but everyone starts from zero when the train challenge is
announced.

**Sponsor challenges:** during round 1 each sponsor has its own room. Queue in front of it; you get 3 minutes
to explain how your project pushed that sponsor's tech to its limits. Challenges are independent of the main
track: a team can win one without being a finalist.

## Sponsor challenges (don't count toward the top 40)

### boat: Anti-SaaS, build something absurdly technical
Build the opposite of a B2B SaaS: the project that makes another engineer ask "how is that even possible?" Go
down the stack, remove layers, beat the baseline everyone uses, or put a fleet of machines to work on something
no single laptop could do. Use boat sandboxes as the compute: one VM pushed to its limit, or hundreds forked and
working together. Judged **only on technical novelty**. Contact Kirill for plans and credits.
- **boat gives:** full Ubuntu VMs ready in seconds (not containers), with Docker, Node, Python, Go, Rust and the
  usual coding agents; sizes up to xlarge (16 vCPU, 32 GB RAM, 251 GB disk), **no GPU**; fork one sandbox into
  many and prompt each, stop and resume with snapshots; a public IPv6 address and public URLs for ports, no
  egress billing; CLI, REST API, Python and TypeScript SDKs.
- **Requirements:** boat is part of how the project works (the compute, the fleet or the fork tree runs on
  boat, not only the demo) · **numbers**: every "faster", "smaller" or "more" comes with a baseline and a
  script that can be rerun · built during the hack.
- **Ideas:** sync for massive swarms (hundreds of cloud agents and the local machine on one state) · a
  real-world simulation where every VM is an actor · "delete the stack": an inference engine, database or
  server without the usual layers (raw assembly, no libc, a unikernel) that beats the standard tool on the
  same boat VM; llama.cpp on CPU is a fair target.
- **Judging:** technical depth and pushing the limit 50% (how hard, how far down the stack, measured gains over
  a real baseline) · explanation and demonstration 50% (clear justification, proven live). **Kirill (CTO)
  judges every entry on Thu before 18:15**; the winner is announced on stage.
- **Prizes:** $10K / $5K / $2.5K in boat credits, plus a year of the boat plan and a surprise item per winning team.

### Verda: build on the full-stack AI cloud
A bounty during the Ground Hack only (not the train). Top 3 share €10,000 in cloud credits (€10K / €5K /
€2.5K as listed). Open to every track.
- **Requirements:** at least one Verda service runs the solution (not a side feature) · document the process
  from first idea to prototype and why each Verda product · **post a summary link in Verda's Discord channel** ·
  built during Arctic Express.
- **Ideas by product:** Inference API (frontier open-weight models, in development or served in the app) · GPU
  instances or Instant Clusters (train or fine-tune on another challenge's data) · CPU instances (host an
  agentic app that calls model APIs and tools) · Serverless containers (host a model where scale and cost
  matter, and show it under load).
- Docs: docs.verda.com. Verda is a Helsinki-founded full-stack AI cloud (offices in London and San Francisco,
  over $450M raised).

## Rules
- Build entirely during the event. No prior commits to the repo.
- Open-source libraries, APIs and pre-trained models allowed if properly credited.
- Submit all code and demos before the deadline to be eligible.
- Follow the law, ethical AI practices and the Code of Conduct. Never use data without consent.
- Use partner and sponsor APIs per their terms of service.
- Organizers may disqualify any team for rule violations or unfair play.

## Code of Conduct
Courtesy to everyone, whatever their background or experience · zero tolerance for demeaning, threatening or
discriminatory behaviour · compete fairly: help, share, don't sabotage · respect the venue and equipment, clean
up after yourself · wellbeing over winning: rest, eat, check on teammates · if something feels wrong, tell an
organizer; reports stay confidential.
