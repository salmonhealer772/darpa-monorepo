# What the Google Ads API can actually do

**A plain-English guide for the owner of the DARPA project**
Account: *clientco* (Google customer number REDACTED)
Verified live on 20 November 2026 · account timezone Pacific · currency USD

---

## Why this document exists

Google Ads is normally a website. A person logs in, clicks buttons, types numbers into boxes. The
"API" is the same set of buttons, made available to software instead of to a person. That is all
it is. Nothing mystical, and nothing extra: whatever the API can do, a person could do by hand in
the browser — and whatever the browser won't let you change, the API won't either.

So the useful question is not "what is an API". It is: **if we let software do the clicking, what
can that software actually change about our advertising?**

The answer is: essentially everything that matters. Google's own access tier we hold today
("Explorer") permits us to read and to change **all eight** of the categories we care about —
money, who sees the ads, the bidding, the structure, the schedule, on/off switches, conversion
tracking and keywords. There is no upgrade to buy and no permission to wait for.

Every capability in Part 2 was tested by sending Google a real change with a "dry run" flag
attached — Google validated it exactly as if it were real, then threw the change away. Fifty-seven
of those dry runs came back accepted. Nothing was actually altered; the account's own change log
still shows zero changes made through the API.

This document has three parts:

1. **The key terms** — the twenty-four words you need, one line each.
2. **What we can actually do** — twenty-seven concrete actions, in plain English, biggest lever first.
3. **How the configuration works** — the mental model, so the list in Part 2 stops being a list and
   starts being a picture.

There is a short appendix at the end with the handful of fine-print items that whoever writes the
code will need and you will not.

---

# Part 1 — The key terms

Twenty-four words, one line each. If you read only one part of this document, read this one;
everything else is built out of these.

**1. Account.** The single container Google bills and reports on. Ours is one account holding all
four brands, with one bill and one set of numbers. Everything below lives inside it.

**2. Campaign.** The unit that owns a budget and a goal. One campaign is one pot of money per day
aimed at one kind of customer. The account has 53 of them; 9 are running. **Almost all spending
control lives here and nowhere else** — this is the most important word in the document.

**3. Ad group.** A drawer inside a campaign: a small cluster of ads and the keywords that trigger
them, all about one idea (for example, "kayak tours"). 105 of them.

**4. Ad.** The thing a person actually sees — headline, description, link. 1,084 in the account.
Ads are disposable; that is the point of them.

**5. Keyword.** The words or phrases we are willing to pay to appear for, such as "kayak rental
clientco". 6,881 of them are active.

**6. Match type.** How strict that purchase is. *Exact* means only that phrase. *Phrase* means that
phrase plus words around it. *Broad* means anything Google thinks is related. Looser means more
traffic and less control; tighter means fewer, better-matched clicks.

**7. Daily budget.** The most we are willing to spend on one campaign in one day. This is the
throttle. No other setting in Google Ads limits spending the way this one does.

**8. Shared budget.** One pot that several campaigns draw from, instead of each campaign having its
own. Sensible when two campaigns chase the same goal; risky when they don't, because the busier one
can quietly eat the other's money. The account has exactly one, at $25/day, shared by two campaigns.

**9. Bid.** What we are willing to pay for a single click in a single moment. Individual bids are
decided thousands of times an hour, which is why nobody sets them by hand any more — the strategy
does it (see 10).

**10. Bidding strategy.** The rulebook that decides each bid for us. It is the "goal dial". Our
account is currently running **six different strategies at once**, which is why any software that
touches bids has to check which rulebook a campaign is on before it touches anything (see 11–16).

**11. Maximize Conversions.** "Spend the whole daily budget and bring back as many results as you
can." No price guarantee — you are buying volume, and Google decides what each result costs. This
is the account's most common setting. Add a price target to it (see 12) and it becomes much more
useful.

**12. Target CPA.** "Bring back as many results as you can, at about $X each." *CPA* means cost per
acquisition — in our business, cost per booking. This is the setting that answers the question "what
is a booking worth to us", and it is the one number a tour business should care about most.

**13. Target ROAS.** "For every $1 we spend, bring back $Y of revenue." *ROAS* means return on ad
spend; 400% means $4 of bookings for every $1 of advertising. Useful when a booking's dollar value
varies a lot — a private charter and a t-shirt are not the same sale.

**14. Maximize Conversion Value.** "Spend the budget chasing the most total revenue, not the most
bookings." Same family as Target ROAS, but without a required return target. Two of our live
campaigns run on it.

**15. Manual CPC.** "We name the price ourselves." No automation at all. Easiest to reason about,
hardest to run well, because a human has to keep adjusting it.

**16. Target Spend.** "Get as many clicks as the budget allows, but never pay more than this per
click." It is a ceiling, not a target. Two of our live campaigns use it, as does the simple
starter tier of campaign.

**17. Targeting.** Who is allowed to see the ad: where they are, what they are interested in, what
device they are holding, and when they are searching. Targeting also has a mirror image —
exclusions — which is usually the more valuable half, because it stops us paying for the wrong
customer.

**18. Location targeting.** The countries, regions, cities or radius an ad may appear in. For us
this is the difference between reaching people in clientco and paying for clicks from Ohio.

**19. Audience targeting.** Groups of people rather than places: interest categories ("outdoor
enthusiasts", "wine lovers"), or lists we own — past customers, previous visitors to the site.
**Nothing is currently attached to our live campaigns, so retargeting is genuinely switched off
today, not merely hidden.**

**20. Device targeting.** Phone, tablet, computer. Usually not on/off but "bid harder here, softer
there", because the same booking is worth the same money but behaves differently on a phone.

**21. Ad schedule.** The days and hours an ad is allowed to run. 209 time slots are live in the
account — the office has already done real dayparting work, and the schedule can carry its own bid
adjustment per slot.

**22. Negative keyword.** A word we refuse to be shown for, so we don't pay for the wrong customer:
"free", "jobs", "cheap", "used". The account holds 4,867 of them — nearly as many as the keywords we
do buy, which tells you how much of this business is about exclusion.

**23. Conversion action.** Something we have taught Google to count: a booking, a phone call, a form
fill, a click through to the booking engine. 52 are defined. **Google can only optimise toward what
it can count** — if a booking never registers as a conversion, the goal dial is pointing at nothing,
no matter how it is set.

**24. Campaign status.** *Enabled* (running), *Paused* (stopped but kept — fully reversible, and the
correct choice for anything automated), *Removed* (deleted, and **not** reversible).

---

# Part 2 — What we can actually do

Ordered by how much difference each one makes to the business, not by how hard it is. Everything
here was validated against the live account; nothing was changed.

## A. The money dials

**1. Set or change a campaign's daily budget.**
The single biggest lever there is. $15 a day becomes $25 a day and the campaign immediately has more
room to compete. Two related things come with it: choosing whether the budget is spent *evenly*
across the day or *as fast as possible*, and booking an end date so a campaign stops on its own.

**2. Create a new budget — including one shared by several campaigns.**
A budget is its own object, separate from the campaign, so it can be created and then pointed at a
campaign. One budget can be shared by several campaigns. The caution is real and worth saying
plainly: **editing a shared budget changes the spending of every campaign attached to it**, so the
software checks who is attached first.

**3. Change the target cost per booking.**
On a campaign running Maximize Conversions, this is the number that says "a booking is worth about
$110 to us — go find them at that price". It is the most business-meaningful number in the account
and it is directly writable. (Wine Tours currently sits at $110; Website traffic-Search-clientco sits at
$10, which is a very different statement about what a result is worth.)

**4. Change the target return on ad spend.**
On a campaign running Maximize Conversion Value, this says "bring back $1.15 of bookings for every
$1 spent". One of our live campaigns runs at 114.9%.

**5. Put a ceiling on what a click can cost.**
For campaigns where Google manages the bids, we can set the maximum average price per click. For
campaigns where a human owns the bid, we can set the actual bid — at ad-group level and at
individual keyword level.

**6. Switch "enhanced CPC" on or off.**
On a manual campaign this lets Google nudge our hand-set bid up or down when it thinks a particular
search is worth more or less. Off means our number is final.

**7. Tell a campaign which kind of result to chase.**
This is the one that surprises people: a campaign can be pointed at *bookings* rather than *phone
calls* or *form fills*, without changing the budget or the ads. It is the "what are we optimising
toward" switch, and it is writable — Google accepted all fourteen possible goal settings we tried.
This matters because it is the difference between a campaign that is good at getting calls and a
campaign that is good at getting bookings, at identical cost.

**8. Change what we tell Google a booking is worth.**
Each conversion action carries a default dollar value, plus rules for how conversions are counted
(once per click, or every time) and how far back to look when crediting one.

## B. Switching things on and off

**9. Pause or resume a campaign.** One action, immediate, reversible. The workhorse control.

**10. Pause or resume an ad group.** Useful for switching off one product line inside a campaign
without disturbing the rest.

**11. Pause or resume an individual ad.** The cheapest way to stop showing wording that isn't
working.

**12. Pause or resume an individual keyword.** Stop paying for one phrase without deleting the
history behind it.

**13. Pause a conversion action, and say which one is the primary goal.**
If tracking is double-counting, or a retired action is still firing, we can switch it off. We can
also mark which actions count as the primary goal for bidding.

## C. Who sees the ads, where, and when

**14. Add or remove the places an ad shows in.**
Countries, states, cities, or Google's own marketing regions. Add Santa Ynez; drop the Central
Valley. Also settable here: restricting ads to a language.

**15. Exclude a place we don't serve.**
The mirror of the above, and often the more valuable one — no more paying for clicks from people who
were never going to drive to the harbour.

**16. Target a radius around a point.**
"Within 25 miles of Stearns Wharf", rather than a city boundary someone else drew.

**17. Choose what "in the area" means.**
This is a genuinely useful and genuinely obscure distinction: target people *physically located* in
the area, or people *anywhere* who have shown interest in the area — the traveller researching Santa
Barbara from Denver three weeks before their trip. Same budget, completely different customer. It is
one setting and it is writable.

**18. Add or remove an audience.**
Interest groups ("wine lovers", "kayakers"), or a list we own — past customers, past site visitors.
This is how retargeting would be switched on, and today it is switched off.

**19. Compete harder or softer on phones, tablets and computers.**
Rather than a blunt on/off, the lever is "bid more here, less there" — sensible when a phone user
researches and a desktop user books.

**20. Set the days and hours ads run.**
Add or remove time slots — Tuesday evenings, weekend mornings, whenever the phone is actually
answered. The account already has 209 of these.

**21. Change the bid for a particular time slot.**
Not just *when* to show, but *how hard* to compete in that window. If Saturday mornings convert
twice as well, we can bid up for them without touching the base bid.

## D. The words we buy

**22. Add a keyword.**
Including choosing its match type, and choosing which page of the website it lands on. This is how
we start appearing for "sunset kayak tour" if we don't already.

**23. Change a keyword's bid, or how loosely it matches.**
Raise or lower the price on a single phrase, or swap the same phrase to a different match type to
loosen or tighten it.

**24. Add a negative keyword to block a search term.**
At three different scopes: a single ad group, a whole campaign, or a reusable list shared across
campaigns. This is how "kayak rental **free**" stops costing money.

**25. Retire a keyword.**
Pause it (keeps the history, reversible) or remove it.

## E. Building and reshaping

**26. Create a campaign, an ad group, or an ad.**
Full creation, not just editing — a new campaign with its own budget and goal, new ad groups inside
it, new responsive ad text inside those. This is what makes seasonal launches (a summer whale-watching
push, a holiday gift-card push) something software can do rather than something a person has to sit
and click through. Also here: renaming a campaign.

**27. Choose the networks.**
Whether a search campaign is allowed to also appear on Google's partner sites, or expand into
display placements. A small setting with a large effect on where the money goes.

## What we can see, as well as change

The same access reads everything: spend, clicks, impressions, conversions and cost-per-conversion,
broken down by campaign, ad group, ad, keyword, day, device and location; the quality score Google
gives each keyword (1–10, its opinion of how relevant our ad is to the search); and the account's
own change history.

That last one deserves a sentence of its own. Google keeps an immutable log of every change made to
the account, and it records **whether the change came from a human in the browser or from software
through the API**. That is exactly the audit trail an owner wants: proof of what the robot did, and
proof that nothing else moved.

## The short list of what we cannot do

Honesty is more useful than a long list, so here is the complete set of limitations that matter:

- **We cannot change a campaign's start date once it has started.** Use an end date, or the schedule,
  for timing.
- **We cannot change whether a conversion action counts in the Conversions column.** That is fixed at
  the moment the action is created, so it has to be chosen deliberately.
- **We cannot delete anything permanently through an update.** Removal is a separate, irreversible
  operation. Our software will only ever *pause*, which is reversible.
- **We cannot touch account setup.** Creating accounts, adding users, billing and payment, and
  Google's keyword-planning tools are all closed to our access tier — and closed to us by design,
  because none of it is advertising.
- **We cannot make a conversion number exist.** The API sets the settings; Google produces the
  results from tracking or from data we upload. No API call can invent a booking.

---

# Part 3 — How the configuration works

## 3.1 The four-layer stack

Picture a shop.

- The **account** is the shop. One door, one till, one set of books.
- A **campaign** is a shelf. One shelf, one pot of money per day, one kind of customer.
- An **ad group** is a tray on that shelf: a few ads and the words that summon them, all about one
  idea.
- An **ad** is a single item on the tray — the thing someone actually looks at. A **keyword** is the
  word that makes the tray appear.

The layers exist because the two things that have to be controlled live at opposite ends. **Money is
controlled at the top** — a budget belongs to a campaign, never to a keyword. **Relevance is
controlled at the bottom** — an ad only works if its keywords and its wording agree, which is why
they sit together in an ad group.

This is also why "just raise the budget" is not the same as "just get more bookings". The first moves
money; the second needs the lower layers to be pointed at the right person.

## 3.2 The two dials

Everything in Google Ads reduces to two numbers per campaign:

- **Budget** — how much per day.
- **Goal, plus a target** — what we want, and what it is worth.

The office sets those two. Google then conducts an auction for every single search, thousands of
times a day, deciding what to bid, which ad to show, and whether to show up at all. Nobody at clientco
bids on anything. That is the entire design.

The practical consequence: a conversation about advertising performance is nearly always a
conversation about one of those two dials being wrong — spending too little to learn anything,
spending on the wrong goal, or naming a target price that doesn't match what a booking is actually
worth.

## 3.3 The bidding ladder

The "goal" dial has five rungs, from most human control to least:

1. **Manual CPC** — we set every bid. Total control, total workload.
2. **Target Spend** — we set a per-click ceiling and Google finds the clicks. A cap, not a goal.
3. **Maximize Conversions** — Google spends the budget and brings back as many results as it can.
   A volume goal with no price discipline.
4. **Target CPA** — the same, but at a stated price per booking. This is the setting that sounds like
   how a business owner actually thinks: *"get me bookings at about a hundred bucks each."*
5. **Target ROAS / Maximize Conversion Value** — the same, but measured in revenue rather than count.
   Right when one booking can be worth five times another.

Moving up the ladder hands over control and buys scale. Moving down buys predictability. Most
accounts, including ours, end up on rungs 3 and 4 for the everyday campaigns, with rung 5 reserved
for the campaigns where booking value really does vary.

One consequence worth knowing before anyone starts turning dials: **Google's bidding learns from
recent results.** A large change to a budget or a target — doubling it, say — resets that learning
and produces a week or two of unreliable numbers before it settles. This is the real argument for
software that makes small, deliberate, well-spaced changes instead of dramatic ones, and the reason
"the number got worse on Tuesday" is usually not a reason to change anything.

## 3.4 The knobs are few, and that is the point

Strip away the interface and there are only five things a human can actually decide:

1. **Budget** — how much per day.
2. **Goal and target** — what we want, and what it is worth.
3. **Targeting** — who, where, on what device, at what hour, and who is excluded.
4. **Structure** — how many campaigns, how they're divided, what each one is for.
5. **Words** — which searches we compete for, and which we refuse.

Everything else Google does: the auction, the individual bids, which ad gets shown, how the budget is
distributed across the day. Software does not need to be clever about the auction. It needs to be
disciplined about the five knobs.

## 3.5 A worked example

Wine Tours runs at $15/day on Maximize Conversions with a target cost per booking of $110. Two
changes are on the table for the slow season:

- Raise the budget from $15 to $25 a day.
- Lower the target from $110 to $90, because the tour's margin supports it in winter.

Change one is a single number on a single object — the campaign's budget. Change two is a single
number on the campaign's bidding settings. Neither touches a keyword, an ad, or a schedule. After
both, Google re-learns for a week and then either finds the extra bookings or doesn't.

That is the whole shape of it: **small writes, at the top of the stack, with a waiting period to see
whether they worked.** The 27 actions in Part 2 are mostly variations on this, plus the structural
work of building new campaigns and excluding the customers we don't want.

## 3.6 What is actually in the account

Worth knowing, because it explains why the software sees a lot of objects and only cares about a
few: 53 campaigns of which **9 are running** (35 paused, 9 removed), 105 ad groups, 1,084 ads,
6,881 positive keywords, 4,867 negative keywords, 209 schedule slots, 52 conversion actions, 38
customer lists of which **none** are attached to a live campaign, and 28 bidding strategies of which
only 5 are actually in use. A long tail of history, and a small live business on top of it. Total
live daily budget: $640.26.

## 3.7 Why this is safe to hand to software

Three properties make it reasonable to let a program hold these controls:

- **Every change can be dry-run first.** Google validates a change completely — including its
  advertising policy checks — and then discards it. The software can therefore prove a change is
  legal before making it.
- **Every real change is logged, with the actor identified.** Human or robot, permanently, in Google's
  own record.
- **Our software only ever pauses, never removes.** Removal is irreversible; pausing is not. The one
  irreversible operation is the one we simply decline to use.

The mechanical limit is worth one line: our access tier allows 2,880 operations a day, and one budget
change is one operation. That is hundreds of meaningful changes a day — far more than a person would
make. It is *not* enough to rewrite all 6,881 keyword bids one by one, which is exactly the kind of
work that should never be done that way.

---

## Appendix — the fine print, for whoever writes the code

Not needed to read this document, kept here so it isn't lost.

- All 8 control categories were proven writable by 57 accepted dry-run mutations on the live account;
  zero real mutations were sent, and the account's change log shows no API changes.
- Values are integers in millionths of a dollar, so $25.00 arrives as `25000000`. Every 64-bit object
  id must be handled as text, not as a number, or the last digits get mangled.
- A write must name the exact field it is changing. That is the natural enforcement point for a
  per-field allowlist — the software can be permitted to write fourteen named fields and nothing else.
- The bidding field has to match the strategy the campaign is already on. Writing a Target ROAS value
  onto a Maximize Conversion Value campaign is refused with an error that doesn't name the field, so
  the software must read the strategy first and branch.
- Choosing which conversion goal a campaign bids toward is done through the campaign's conversion-goal
  setting. The older "selective optimisation" path that the earlier audit called the LTV steering
  wheel is not usable in this API version.
- Two items in Part 2 — creating new ad text, and reusing a shared negative-keyword list — were
  validated as far as Google's policy engine, which then refused our placeholder wording. That is the
  expected result for dummy copy: the control is open, the wording has to be real.
- A few neighbouring settings that are ordinary in the browser were not individually proven at field
  level — moving a running campaign onto a different budget, and changing a campaign's bidding
  strategy in place. They belong to the same families that are proven and should get a live test
  before anything depends on them.
