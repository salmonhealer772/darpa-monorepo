# What We Can Actually Do With Meta Ads (Facebook / Instagram)

**A plain-English guide for anyone who has never opened Meta's ad platform.**
Written 20 November 2026. No jargon assumed, no prior experience needed.

---

## If you read only one screen

- **We can see everything.** Every campaign, ad, budget, audience, and every dollar spent since 2021 is readable by our software, without anyone logging into Meta's website.
- **We can change almost everything.** Budgets, who an ad targets, when it runs, how much we're willing to pay, whether it's on or off, and the ads themselves — all of it can be changed from a line of code instead of a click in Meta's menus.
- **One thing we cannot change:** the settings of the tracking pixels. Three of the four pixels our ads depend on belong to another company's ad account (a previous agency's), so we can read the *results* they report but not their *settings*.
- **Nothing has been changed yet.** This audit only read. No budget, campaign, audience or ad was touched.
- **Meta is asleep right now.** All 35 campaigns are switched off for the winter. That makes this the safest possible moment to try things.

The rest of this document explains the words (Part 1), exactly what we can do (Part 2), and how the whole thing is put together (Part 3).

---

# PART 1 — The Key Terms

Twenty words. If you know these, you can follow any conversation about the ad account.

**1. Ad account.**
The container that holds everything for one business on Meta — all the campaigns, all the ads, all the audiences, and the payment method. Ours is named "clientco" and has been running since April 2021. Every number in this document lives inside it.

**2. Campaign.**
A folder that groups ads around one goal and one season — for example "SBWCT | May 2026 (Sales)" or "clientco | Last-Minute Gifts Promo 2025". A campaign holds the *purpose* (bookings, enquiries, reach) and, in many cases, the money.

**3. Ad set.**
The most important level, and the one people skip over. An ad set decides **who** sees the ads, **how much** is spent, **when** it runs, and **what Meta should chase** on our behalf. Almost every useful lever lives here, not at the campaign level.

**4. Ad.**
One actual advertisement — one picture or video with one set of words, running inside an ad set. Today we have 161 ads sitting in 73 ad sets.

**5. Creative.**
The content itself, stored separately from the ad: the image or video, the headline, the body text, the button ("Book Now"), and the web address it points to. Creatives live in a shared library and can be reused on many ads. We have 677 of them for 161 ads, plus 220 images and 227 videos.

**6. Daily budget.**
The most we're willing to spend on a given ad set (or campaign) in a day. Meta treats it as an average over the week, so one day can run slightly over and another slightly under. Our ad sets currently run between $5 and $60 a day; Meta's floor for our account is $1.00 a day.

**7. Lifetime budget.**
A total amount for a fixed window rather than a per-day amount — "spend $2,000 between 1 May and 30 September, however you like". Meta then paces it out. We have only two of these, both tiny one-off promotions from 2021.

**8. Spend cap.**
A hard ceiling on total spend for the whole ad account, on top of any daily budgets. It is a safety net, not a plan: it says "never exceed this, no matter what the campaigns are told to do". Ours is currently set to zero, which means **no cap at all**.

**9. CBO — campaign budget optimization.**
One of the two ways money can be arranged. The budget sits on the *campaign*, and Meta divides it among that campaign's ad sets however it thinks will perform best. 16 of our 35 campaigns work this way.

**10. ABO — ad set budget optimization.**
The other arrangement. The campaign has no money of its own; each ad set carries its own budget, and *we* decide the split. 19 of our 35 campaigns work this way.

**11. Optimization goal.**
What we ask Meta to chase. It is the single most consequential setting on an ad set, because it tells Meta which people to go after: link clicks, landing page views, purchases, reach, video views, phone calls, engagement. Today our ad sets are split between link clicks (36), landing page views (15), purchases (13), engagement (6), calls (1), impressions (1) and reach (1). When we say "optimize for purchases", we are telling Meta to find people who buy, and to ignore people who merely click.

**12. Billing event.**
What we are actually charged for. All 73 of our ad sets are billed on **impressions** — we pay per thousand times an ad is shown, not per click or per booking. (A "click" setting also exists, but it cannot be changed on an ad set that already exists; it has to be chosen when the ad set is created.)

**13. Bid amount.**
The most we're willing to pay for the thing we're optimizing for. At the moment we never set one: all 73 ad sets use Meta's fully automatic bidding, where Meta decides the price in the auction second by second. Setting a bid amount means putting a ceiling on what Meta may pay — a lever we own but have never pulled.

**14. Targeting.**
The description of who should see the ad. Four ingredients: **where** people are (cities with a radius, or counties), **how old** they are, **which apps and positions** the ad appears in (Facebook feed, Facebook stories, Instagram reels, and so on), and **what they're interested in**. Meta's catalogue has 302 interest categories and a searchable list of every city, region and country.

**15. Custom audience.**
A specific list of real people rather than a description of them: our email subscribers, our website visitors, people who watched a video. We build the list once and then aim ad sets at it. We have 12 of these today, mostly uploaded email lists.

**16. Exclusion.**
The mirror image of a custom audience: "show this to the people in this group, *except* these people". The classic use is not paying to advertise a kayak tour to someone who has already booked it. Meta supports this fully. We have never used it — zero of our 73 ad sets exclude anybody.

**17. Pixel.**
The small piece of code on our websites that reports back to Meta what visitors did: viewed a page, added something to a cart, completed a booking. It is how Meta knows a booking happened at all, and therefore how it learns whom to find. We have four pixels in play; only one of them is ours to configure.

**18. Scheduling.**
Two separate ideas. **Start and end times**: the exact moment an ad set begins and finishes (every one of our ad sets has a start time; 60 of 73 also have an end). **Dayparting**: only running on certain days or hours — Tuesday to Thursday, 9am to 6pm, for instance. We have never used dayparting.

**19. Status.**
The on/off switch. **Active** means running, **paused** means stopped but fully intact (history, settings and reporting all kept), **archived** means put away — it disappears from the working lists but its past results still count. There is also an *effective* status, which is what Meta is actually doing; the two can disagree. An ad that failed Meta's review can be switched "active" and still never run.

**20. Learning phase.**
The stretch of days after a meaningful change, when Meta is relearning who responds to the ad. Restarting it costs performance for a while. This is why some settings are *possible* to change but not *free* to change — the API will accept the change, and the ad will underperform for a week afterwards.

---

# PART 2 — What We Can Actually Do

Forty-one concrete actions, all of them verified as available against our ad account. They are grouped roughly by what a person would want to do, not by how the software is built.

### Money

**1. Read what was actually spent, and what it bought** — by day, by campaign, by ad set, or by individual ad. Spend, impressions, clicks, and whatever result each ad set is chasing.

**2. See how much of a budget has been used and how much is left.**

**3. Set or change an ad set's daily budget.** This is the everyday money lever: "this kayak ad set gets $40 a day instead of $25". The floor is $1.00 a day.

**4. Set or change a campaign's daily budget** — for the 16 campaigns where the money lives at the campaign level. (On the other 19, writing a campaign budget doesn't just change a number: Meta flips the campaign into the campaign-budget model and zeroes the ad-set budgets underneath it. We read the arrangement first, every time.)

**5. Set a lifetime budget** — "spend up to $2,000 across the summer" — on a campaign or on an individual ad set.

**6. Move money between ad sets inside one campaign** — raise one, lower another, as a single coordinated change.

**7. Put a total ceiling on the account's spending** so that no combination of campaigns and daily budgets can exceed a number we choose. Today there is no ceiling at all.

**8. Check which of the two money arrangements a campaign uses** before touching it (16 campaigns keep their budget at the campaign level, 19 at the ad-set level). This is a read, but it is the read that stops us from accidentally zeroing somebody's budget.

### Switching things on and off

**9. Pause or resume a campaign.** One command, whole campaign.

**10. Pause or resume an ad set** — the useful middle ground: keep a campaign alive while stopping one underperforming slice of it.

**11. Pause or resume a single ad** — stop one picture or video while its siblings keep running.

**12. Archive something, or delete it.** Archiving puts an object away and keeps all of its history and reporting. Deleting removes it, and its results vanish from the reports too. Deleting works, but it is the one action with no undo, so it stays a last resort.

**13. Read the account's change log** — who changed what, and when. This matters because two people at the office (Suzanne and Will) can also edit things by hand in Meta's website, and our automation needs to see their changes rather than fight them.

### Who the ads are shown to

**14. Change where the ads run** — add or remove cities with a radius, target whole counties, and exclude areas we don't serve.

**15. Change the age range.** Any minimum and maximum.

**16. Change the gender** the ad is aimed at.

**17. Choose the apps and positions** — Facebook feed, stories, reels, profile feeds; Instagram stream, stories, reels, explore; Messenger; the Audience Network; mobile or desktop; iPhone or Android.

**18. Add or remove interests** — the "Luxury Travel", "Kayaking" style descriptors (one live ad set uses twelve of them). We can also search Meta's full catalogue of 302 interest categories to find the exact one rather than guessing at a name.

**19. Build a new custom audience from a customer list** — our email subscribers, uploaded as scrambled (hashed) email addresses and phone numbers so Meta never sees the raw data.

**20. Build a website-visitor audience from the pixel** — "everyone who visited the wine tours site in the last 180 days", to be retargeted later.

**21. Aim an ad set at a custom audience.** 18 of our 73 ad sets already do this with a Mailchimp list.

**22. Exclude an audience from an ad set** — stop showing ads to people who already booked, or to our own staff and existing customers. Fully supported; never used.

**23. Exclude a geography** — leave out a city, a county or a region.

**24. Ask Meta how many people a targeting setup reaches, before spending anything.** As a sanity check: clientco within 25 miles, ages 21–65, comes back as roughly 267,000–315,000 people.

**25. Turn Meta's automatic audience expansion on or off.** Left on, Meta will quietly widen beyond the audience we described if it thinks it can find cheaper results. It is currently on for 25 of our ad sets.

### Bidding and what Meta chases

**26. Choose the optimization goal when an ad set is created** — purchases, landing page views, link clicks, reach, calls, and so on. This is the "what are we asking Meta to find for us" decision. Changing it on an ad set that is already running is possible in principle but effectively a rebuild: it resets learning and Meta rejects several of the switch-overs outright.

**27. Switch an ad set from fully automatic bidding to a capped strategy** — a fixed maximum bid, a target average cost, or a minimum return target. All 73 ad sets run pure automatic today; we have never capped anything.

**28. Set the actual bid amount** — the maximum we'll pay per result.

**29. Set a minimum return-on-ad-spend floor** — "don't spend unless we're getting at least $2 of bookings for every $1 of ads".

**30. Change how the budget is paced** — spread evenly across the day, or spend fast and early.

### When ads run

**31. Set an ad set's start date and time.**

**32. Set an ad set's end date and time**, and a campaign's stop time. Pushing a finish line further out is easy; pulling it earlier than "now" is done by pausing.

**33. Daypart the delivery** — run only on chosen days of the week and chosen hours of the day (for instance, only when the phone lines are staffed). Supported by the API, unused by us.

**34. Cap how often one person sees an ad** in a given window.

### Building things

**35. Create a new campaign.** One quirk: Meta requires a declaration of any "special ad category" (housing, credit, employment, politics). None apply to a kayak tour company, so the answer is "none" — but the field is mandatory and an omission is the reason an earlier test-create was rejected.

**36. Create a new ad set** inside an existing campaign.

**37. Create a new ad.**

**38. Upload new images and videos** into the shared asset library.

**39. Build a new creative** — image or video plus headline, text, button and destination link.

**40. Swap the creative on an existing ad**, which is how an ad gets refreshed without rebuilding everything around it. Any creative change sends the ad back through Meta's review.

### And one more that is only reading

**41. Read the conversion results reported by all four pixels** — including the three whose settings we cannot touch. Our ability to report on bookings is not affected by the pixel restriction; only our ability to reconfigure those pixels is.

### What we cannot do

- **Move an ad set into a different campaign, or an ad into a different ad set.** The family tree is fixed once it exists. "Moving" something means building a new one and pointing the same creative at it.
- **Change the billing event, the destination, or the attribution window on an ad set that already exists.** These are chosen at creation and then frozen.
- **Read or change the settings of three of our four pixels.** They belong to another ad account. This is an ownership boundary, not a permission we forgot to ask for.
- **Fix the wrongly-reported purchase value** (see Part 3, last section). The repair happens in the website's tag manager or in the account that owns the pixel, not here.
- **Bring a rejected ad back to life.** Meta's answer is "make the changes and create a new ad" — and it enforces that.
- **Change a campaign's start time** after it has been created. (Its stop time is changeable.)

---

# PART 3 — How the Configuration Actually Works

### 3.1 Four levels, one inside the next

    Ad account            "clientco"
      └── Campaign        a season + a purpose   (35 of them)
            └── Ad set    the control panel     (73 of them)
                  └── Ad  one picture or video  (161 of them)
                        └── Creative  the image, words and link  (677 in the library)

Everything is a container for the thing below it. The account holds the money and the payment method; the campaign holds the season and the purpose; the ad set holds the decisions; the ad holds the content.

### 3.2 The ad set is the control panel

This is the idea that makes the whole system click. An ad set is one sentence:

> **Show THIS ad to THESE people, with THIS budget, at THIS time, chasing THIS goal.**

Every lever in Part 2 that isn't "build something" or "switch something off" is a word in that sentence, and the ad set is where the words live. Here is one of ours, translated from its raw settings:

> *"This Is Your Sign"* (clientco Wine Country) shows to people aged 21–65 in six cities each targeted within a 50-mile radius (clientco and Long Beach among them), plus clientco County — on Facebook feed, stories, reels and profile feeds, and on Instagram stream, stories, reels and explore — on phones and desktops, who match twelve interests including Luxury Travel, and who are also on the Mailchimp Wine June 2026 list. Nobody is excluded.

That is a complete advertising decision, expressed as settings. Which is why budgets, targeting, scheduling and bidding all live at this level rather than at the campaign.

Two practical consequences:

- **A change made at the campaign level can be overridden lower down.** An ad set's own schedule beats the campaign's.
- **A change made here doesn't affect siblings.** Editing one ad set never moves money or audience on another, which is what makes careful, one-at-a-time changes safe.

### 3.3 Two ways to arrange money — and why mixing them up is expensive

| | Where the budget sits | How many campaigns |
|---|---|---|
| **CBO** (campaign budget optimization) | On the campaign. Meta splits it among the ad sets. | 16 of 35 |
| **ABO** (ad set budget optimization) | On each ad set. We choose the split. | 19 of 35 |

Both are live in our account at the same time. This matters because the instruction "set this campaign's budget to $150 a day" means something completely different depending on which arrangement you're looking at:

- On a **CBO** campaign it is one number, and Meta does the dividing.
- On an **ABO** campaign there is no such number. The equivalent is "set every ad set underneath it", one at a time.

And the trap: writing a campaign budget onto an ABO campaign doesn't add a number, it *converts* the campaign — Meta switches it to the campaign-budget model and zeroes the ad-set budgets. So the arrangement gets read before every money change. We can read it instantly for all 35 campaigns.

### 3.4 Where things stand today

| | |
|---|---|
| Campaigns | 35 — **all paused** |
| Ad sets | 73 — **all paused** |
| Ads | 161 — 160 paused, **1 rejected in review and unrevivable** |
| Creatives / images / videos | 677 / 220 / 227 |
| Custom audiences | 12 (mostly uploaded email lists; one lookalike that failed to build; one website audience of about 20 people) |
| Pixels | 4 in use — 1 ours, 3 owned by another ad account |
| Lifetime spend | $25,420.43 |
| Last day anything was spent | 30 September 2026 |
| Spend in the last 30 days | $0 |
| Bid caps in use | 0 of 73 ad sets |
| Audience exclusions in use | 0 of 73 ad sets |
| Dayparting in use | 0 of 73 ad sets |
| Total-spend cap | none |
| People who can also edit by hand | 2 (Suzanne, Will) |

Meta is a summer channel for us: roughly $1,500 in a typical summer month, and nothing at all between October and May. Right now the entire account is switched off and has delivered zero impressions for a month.

### 3.5 Three levers we own and have never pulled

Every one of these is fully available through the API, and every one is currently unused — which is unusual, and useful:

- **Bid caps.** Today Meta pays whatever the auction asks, within the daily budget. A cap puts a ceiling on the price per result. There is nothing to break, because no cap exists to conflict with.
- **Exclusions.** Today every ad set talks to everybody it can reach. Excluding existing customers is the single cheapest improvement available to any tour business, and we have never done it.
- **Dayparting.** Today ads run around the clock when the account is on. Running only during booking-friendly hours is a setting, not a rebuild.

These are the safest possible first experiments precisely because nothing incumbent is being overridden.

### 3.6 Why now is the safe moment

The account is fully paused, has spent nothing in 30 days, and has no live auction to disturb. That makes a genuine end-to-end test possible: change one number on one old, paused ad set by a dollar, read it back, check the change log to confirm the write was recorded, then put it back. Nothing is delivered while that happens, because nothing is running.

That single cycle is the difference between *"the documentation says we can"* and *"we did it and here is the receipt"*. It is the one thing this audit has deliberately not done.

### 3.7 What a change costs you besides the click

Two things happen after a real change, and both are worth knowing before you ask for one:

- **Review.** Any change to an ad's content — a new creative, new text, a new link — sends it back to Meta's human-and-machine review before it can run. Budget and targeting changes do not.
- **Learning.** Meaningful changes restart the learning phase. Meta needs a few days and a minimum number of results to relearn who responds. The API will happily accept a change that costs a week of performance, so "can we?" and "should we?" are separate questions.

There is also a quiet trap in the reporting: an object can be set to **active** and still not run, because its parent is paused or because Meta rejected it. So "did my change take effect?" is answered by reading the setting back, not by looking for spend.

### 3.8 What "7 of 8 writable" actually means

The technical audit maps **eight areas of control** over the ad account, and asks of each: can our software read it, and can our software change it?

1. Budget allocation — **read and change**
2. Targeting and audiences — **read and change**
3. Bidding (goal, billing, bid amount) — **read and change**
4. Structure (campaigns, ad sets, ads) — **read and change**
5. Scheduling — **read and change**
6. Status (on, off, archived) — **read and change**
7. Creatives and the asset library — **read and change**
8. Pixel and conversion settings — **partly readable, not changeable**

So "8 dimensions mapped, 7 writable, 1 restricted" is just that list in shorthand. Seven of the eight areas we can genuinely operate. The eighth — the pixel configuration — we can only partly look at, and for three of our four pixels not even that: they return a flat "permission denied" because they belong to a different ad account, not because our key is weak. We can still read every conversion they report.

One caveat on the key itself: our credential is a permanent, never-expiring system user with broad permissions — it can also post to our Facebook pages and Instagram accounts, and read leads and catalogues. A tool whose only job is moving ad money should not hold publishing rights over the brands' social accounts. Narrowing that key is a recommended cleanup, not a blocker.

### 3.9 The one number we can see and cannot fix

Meta's reports show **$29.7 million** of purchase value on 384 purchases — about **$77,000 per booking**. Our tours cost $50–$500. The website is sending Meta a wrong value on the purchase event.

We can read this, and we can see that it is wrong, but we cannot repair it through this connection: the fix belongs in the website's tag manager, or with the account that owns the pixel. Until it is fixed, any "return on ad spend" figure from Meta is meaningless — not slightly off, but wrong by roughly two orders of magnitude. Every other number in this document is sound.

### 3.10 In one paragraph

Meta's ad system is four stacked containers, and the third one — the ad set — is where the real decisions live: who sees the ad, how much is spent, when it runs, and what Meta is asked to chase. Our software can read all of it and change nearly all of it, exactly as a person could by clicking, except faster and without anybody logging in. The single genuine limit is the tracking pixels, three of which belong to somebody else. The account is asleep for the winter, has never used a bid cap, an exclusion or dayparting, and has nothing to interrupt — which makes the next month the cheapest possible time to prove the controls work.

---

*Source: the Meta Marketing API capability audit of 20 November 2026, ad account act_REDACTED. Every figure and every capability above is drawn from that audit; nothing here has been added by inference. Nothing was changed in the ad account to produce this document — the audit was read-only, and remains so.*
