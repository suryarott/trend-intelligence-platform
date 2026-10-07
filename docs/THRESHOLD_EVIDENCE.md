# Evidence behind the numbers in the upload analysis

Rule: a number that decides what a client sees is either measured on real data (and says how, on how much) or marked as not
yet known. `apps/api/scripts/threshold_evidence.py` re-measures all of this from the database (read only); run it as the data
grows. Measured on production on 2026-10-07, after four test clients (15 products each) and the daily collections.

## 1. How many signals to classify per trend (purchase intent): 40 a run

What it is: relevance scoring asks the model whether each signal of a trend shows buying intent and uses the share (weight 0.15
of trend strength). Classifying all of a trend's signals took 25 minutes, so a run classifies at most 40, newest first; the rest
on later runs.

Measured: two trends have 100+ classified signals. One (355 signals) has a share of 12.7%: a random sample of 40 is off by 3.9
points on average and 95% of samples are within 9.8 points (n=20: 12.7; n=80: 6.4). The other (620 signals) is 0% and any sample
gives 0%. Arithmetic for the worst case (a share of 50%): 95% of samples of 40 are within 15.5 points, which is 2.3 points of the
0-100 trend strength at weight 0.15.

Verdict: **supported by measurement.** The cap changes a trend's strength by about 1.5 points (2.3 at worst), well inside what
the rest of the score varies by. Open: only two trends had enough data; the script shows more as they appear.

## 2. When a hashtag is "real": no cutoff

What it was: a 100-post minimum, to avoid counting a made-up tag as a conversation (TikTok answers for any string).

Measured: TikTok post counts of the 28 tags counted: 1, 2, 6, 9, 11, 43, 101, 242, 274, 274, 813, 1,224, 1,402, 2,016 ... up to
10.7 million. Instagram (25 tags): 27, 63, 109, 155, 203, 240, 283, 297, 439, 913 ... There is no gap: made-up strings land
anywhere from 1 to a few hundred, and so do small real tags. **A cutoff at 100 is not supported, so it is removed.**

What the data does support: a count is only useful if growth shows on it. Instagram rounds to 10 posts, which is 7% of a 150-post
tag and 0.001% of an 887,000-post one. So a long phrase is counted under its own tag and its broadest ("foldable aluminum laptop
stand" and #laptopstand) and the one with more posts is kept (`tag_for`); the one in between is not counted.

Open: whether the bigger tag also predicts better is untested (see 4).

## 3. The velocity of recent videos (views a day): it measures size, not momentum

What it was: the median views a day of a phrase's five fastest videos from the last 14 days, scaled so 500 a day is 19 and 500,000 a
day is 100, labelled "Taking off / Heating up / Steady / Quiet" from 75 / 50 / 25.

Measured on 19 phrases with 3+ usable videos (Spearman rank correlation, permutation p-value):

| Velocity against | rho | p |
|---|---|---|
| monthly searches (how big the topic is) | +0.73 | 0.001 |
| TikTok hashtag total views (how big) | +0.73 | 0.001 |
| Google 4-week momentum (is it rising) | +0.08 | 0.75 |
| Google year on year | -0.10 | 0.69 |
| Google score | +0.23 | 0.36 |

The velocity tracks how big a topic is and says nothing about whether it is rising. The scale's top anchor (500,000 a day) was never
reached: the highest phrase measured is 72,000 a day ("t shirt", a huge, steady topic). **"Taking off" for a high velocity is not
supported by the data**: it would call a big, steady product "taking off".

Change made (2026-10-07, approved): show it as **reach**, a rank among the products we track ("more
attention than 70% of 19 tracked products", with the count), and show **momentum** only as the measured weekly change in a
hashtag's posts between two counts, as a number, with no verbal label until it is validated (see 4).

Done: the score and the labels are gone from the code, the API and the screen; the column shows the rank and the number, and the
momentum as a number (`docs/ONBOARDING_PIPELINE.md`, "Social attention"). Two bugs the review found went with it: growth is now the
latest stretch (it averaged the whole history: a tag that grew fivefold and then stopped read as +14.4% a week), and the reading is
as of the day the videos were collected (it was recomputed at read time and vanished after 14 days).

## 3b. Other ways to measure virality, tried on the same data (2026-10-07)

Section 3 showed that views a day measures size. Four other candidates were computed on production (14 phrases with 3+ TikTok videos in
their newest collection; read only; each correlated, rank correlation with a permutation p, against size = monthly searches and against
"rising" = Google 4-week momentum). With n = 14 nothing here can be called validated; the table says what each one is and what it showed.

| Candidate | What it is | vs size (searches) | vs Google 4-week momentum | Verdict |
|---|---|---|---|---|
| Velocity (the current reach) | views a day of the 5 fastest recent videos | +0.62, p 0.022 | +0.16, p 0.61 | tracks size: kept as a rank, never a verdict |
| Share rate | median shares / views | -0.22, p 0.44 | -0.46, p 0.11 | no support; median is 0.13% and many videos have 0 shares |
| Save rate | median saves / views | +0.07, p 0.82 | -0.51, p 0.07 | no support (if anything the opposite sign) |
| **Attention against size** | velocity against what the phrase's monthly searches predict (straight line through log views a day and log searches, fitted across the tracked phrases) | +0.05 (by construction) | **+0.30, p 0.33** | the only candidate with a positive sign against "rising"; not significant; **built** |
| Reach beyond followers | views / the author's followers (a video that travelled past its author's audience) | not measured | not measured | needs the author's audience, which the collector dropped: **now stored** (`followers` in each video's metrics, TikTok `authorMeta.fans`, YouTube `numberOfSubscribers`), so this can be computed from the collections after this change |
| Amazon sales per review | Amazon's "bought in the past month" / reviews (`docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md`) | not measured | not measured | **built** as a ranking of fast sellers inside each phrase; whether it means "new" needs the week-over-week snapshots |

**Built from this:** `attention_vs_size` in `app/virality.py`, shown as "N times the attention a topic of its size usually gets (from M tracked
phrases)". It is a measured ratio, not a verdict: it is shown only when 10+ tracked phrases have both a reading and a search volume (a line
has two parameters; this is 5 per parameter, a choice, not a finding), and the line moves as phrases are added. Top of the 14 today:
orthopedic dog bed 5.8 times, throw blanket 4.7, oversized t shirt 3.6; bottom: bamboo drawer organizer 0.13, wireless charging stand 0.29.

**Not built, on purpose:** a single "virality score" or an "n of 4 signals agree" count. Every input above is unvalidated, and a composite
would hide that. It becomes possible when section 4's test (30+ readings checked 28 days later) shows which inputs predict anything.

## 4. How momentum will be validated

Nothing can be validated today: the first second counts arrive about 6 days after each client's first one (2026-10-13), and a
reading needs another 28 days to be compared with what followed.

Every input is already kept with its date (collected videos with the day they were collected, hashtag counts by day, Google's
weekly series), so any later question can be answered from history without having recorded anything special. The plan:

- For each phrase, at each count: its weekly growth (or its reach rank) against how much Google's 4-week momentum, and the client's own
  sales, moved over the following 28 days.
- A rank correlation with a permutation p-value, as in 3. A verbal label ("taking off") is allowed only when there are 30+ pairs, the
  correlation is positive and p is below 0.05. Until then momentum is a number.
- The growth bands (0.5 / 2 / 5 / 10% a week) are unmeasured. They will be replaced by percentiles of the weekly growth actually
  observed across tracked phrases once there are a few weeks of it.
- `threshold_evidence.py` part D reports how many phrases have counts 28+ days apart, so it says when this is possible.

## 5. Other numbers that are still unmeasured

The engagement bonus (10% response rate adds 10 points), using the median of the top 5 videos, needing 3 videos, the 14-day window,
the 5 days between counts (Instagram's rounding makes shorter gaps meaningless: stated in `docs/APIFY_PROBE_2026-10.md`), the 6-day
recount, and the trend scoring weights in `scoring_rules` (calibrated separately by the outcome ledger, `docs/OUTCOME_LEDGER.md`).
Each is listed so it is not mistaken for a finding.
