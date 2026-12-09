# Specification

What the Mondo Evidence Browser must do, and why: the instructions it is built
from, word for word, and where each one stands. The README says how the browser
works; this file says what it is for.

**How to keep this file**

- The quoted instructions (sections 2 to 5) are copied word for word, typos
  included, in `text` blocks, so the wording survives any rewrite of the code or
  the model. Never edit them. New instructions get a new dated section.
- The status tables are ours. Update them when an issue or pull request changes
  where an instruction stands.
- Requirement IDs (D-0NN) refer to the Mondo evidence, provenance and confidence
  requirements, which are still a draft.

## 1. Purpose

Mondo is moving to evidence-backed statements: a computed inclusion score ranks
the curation queue, and a human sign-off is what puts a claim into Mondo (D-044,
D-048). Curators use the browser to look at the evidence for a statement, see its
score and sign off. A link from inside Mondo resolves to a record's stable URL.

Still open (Sabrina, section 3): whether the browser is for reviewing, for
displaying the evidence, or both. Her comment on the slides (section 4) leans to
"mainly for internal curators".

## 2. Nico: show every data element (2026-11)

From Nico, when the next iteration of the evidence model (mondo-ai's SIEVE profile)
was added:

```text
@Yasemin Bridges I added the next iteration of the model. This is still pre pre-alpha alpha but its getting there in terms of complexity.. Ask your Claude to give you a sense of the model in an artefact (walk through) and make sure your UI shows every data element somewhere on the site. Doesnt matter where right now for this iteration, just make sure that @Sabrina Toro instructions are preserved in the SPEC.md (edited)
```

What this asks of the browser:

| Instruction | Status |
|---|---|
| A walkthrough of the model | Done: a private walkthrough artifact of the SIEVE profile (EvidencePacket, statements, evidence lines and items, the reference snapshot), with the 126 field paths the merged store fills. |
| Every data element shown somewhere on the site | Done. Every value in every packet is on its record page, outside the raw record: evidence lines and their items in full (ids and types under "Full evidence"), the statement's id and text under "Record details", the reference snapshot under "Sources, releases and rules". A name shown for an id (a predicate's words, a source's name) keeps the id on hover. A browser test checks every value of every fixture packet; the one exception is the packet's top-level type, which the record replaces with the browser's subclass of it. Checked against the full store too (109,541 packets): 277 of its 278 field paths are on the page, the 278th being that type. |
| Sabrina's instructions kept in SPEC.md | This file. |

## 3. Sabrina Toro: review of the browser (2026-11-09)

Sabrina's written review of https://monarch-initiative.github.io/mondo-evidence-browser/,
word for word:

```text
Sabrina Feedback
https://monarch-initiative.github.io/mondo-evidence-browser/
20261109

Proposal:
[evidence](https://docs.google.com/presentation/d/1almBo6sj780D54lyLMyz4EN8w4VBJy6x3cTnZrV-oWg/edit?usp=sharing)



Summary

* The platform is very nice. Great job!
* I need to understand better what the goal of this platform: I think things should be displayed slightly differently if it is used for review or display of evidence or both
* I like the way pages look like, but the information displayed is a little confusing. For example, the evidence page is for “evidence that X is a synonym for MONDO:1234”, but X is nowhere on the page except for the title. It should be clearer that the evidence is for X being the synonym of this Mondo term (eg because it is a synonym of the equivalent term in another source, vs because it is used in PMID:1234)
* Similarly, we need to make it clear that the “accept/reject” means “I agree that X is a synonym for Mondo:1234”



General - home page
0- I know that right now, we are only showing synonyms. The UI shows terminology for “anything beyond synonyms” (eg predicate, claim type,...), which makes it confusing.
For example, what would the default browser look like? Will “predicate” have ALL the predicate for synonym types, mapping equivalency (exact, broad, narrow), and subclasses….? If so, that will be super confusing.
Proposal: on this page, have separate tabs for each claim type. This way, we can be more specific about the names available for “predicate”.
Everything can be the same behind the UI, but the wording needs to be more specific, especially if we bring in Clinicians to review

1- statement under the title is not quite right → needs to be restated
Now: Claims proposed for Mondo, each scored by the evidence behind it. Curators sign them off to accept or reject them.
Proposed:


2- search box:

* Update the following wording (they currently will not make sense to external reviewers)
   * “Value” → what is a “value”? Is it anything that could be reviewed? like “cross reference”?
   * “Predicate” →
   * “Claim type” →


3-What does “candidates” mean?

* Are these “all the synonyms/x-refs/etc” that we know are not in Mondo yet, but we are wondering whether they should be added?
   * If so, they probably should already be in Mondo?
   * (This might require more discussions with Nico and Patrick about the automatic updates in Mondo )
* These “in Mondo” and “candidates” make more sense when the Claim type is already selected. I would put it after the Search box


4- Right now, this is only displaying synonyms. Is the plan to show “everything” (synonyms, x-ref, etc)? The UI might need to be reviewed once we have “everything”

5- info: “How the score is calculated”

* I like that it is explained here, but it seems the placement on the page is a bit confusing
* Could we add the “i” to the score column?
* We also need an easy summary like “a score close to 1 is considered strong evidence, a score under XXX is considered an evidence too weak”



Search results:
1- links to OLS is very slow

2- It is unclear which information links to another page
3- “claim type”, “sources, and “review status” - all link to the same record page. This is confusing as I would have expected DO or Orphanet in “sources” to link to DO and Orphanet
Proposal: do not link from “claim type” or “sources” or “review status”. Instead add a specific link at the end of the row for “view this evidence”

4-

* “Score components” section is good for us, but I don’t think we should share it here. The way it is on the record page is great - just remove it here.
*


* After submission: what does “new” in the review status mean?



*


record page

* Decisions are in the “history”, which is confusing. Can we rename the history section to “review history”? Or just “review”
* It is confusing. This page is saying that myeloid sarcoma has synonym “chloroma”. But “Chloroma” is not see anywhere on the page. So it is difficult to understand that DO and Orphanet terms have this synonym:


* Proposal: show “Chloroma” is exact synonym of myeloid sarcoma (MONDO:###)  → synonym supported by ….

* Proposal: I can make a mockup


How it works/reviewing

* Is this only for review, and not for proposing a new synonym/etc.?
* Does the review status change the score?
   * It doesn’t seem like it
* What does reviewing means?
   * If it means: I agree/disagree that this name is a correct synonym for the Mondo term → there should be another line of evidence to support the synonym
* I was able to submit 2 different review. One person should be able to submit only one review (one can change their mind, but not submit more than one review per term)
* “Guideline or SOP” should be a list of Mondo-approved and documented SOP instead of a text box
* I don’t know what “perspective” is. If it is to keep track of who the reviewers are, we should either
   * Make this field to pick from a list
   * Associate this with the reviewer’s orcid so that one doesn’t have to pick for every single terms.
* When reviewing from the search results, one only have the chose to accept/reject and only rationale is available. What are the reasons for not adding the other options?
* There needs to be a way to add evidence
* We need to be clear about what we are approving/rejecting (eg approving an existing support or being a support)
*



Search:

* Bug: the “x” to remove the last search term doesn’t seem to work properly
* I was searching for “amyotrophic lateral sclerosis” and it found only 3 different terms. I searched for MONDO:0004976 and it found nothing.

* IF it is because not all the data is available, ignore this comment.
* If all the data is there, then there might be a bug (and I’ll have more questions)




Specific questions from Yasemin:

1. Looking at a record through a curator’s eyes, is there anything you’d add, remove or change?
   1. See above


2. Who should be able to make decisions? Anyone with an ORCID, a trusted list of curators only, or a mix where anyone can but curators’ decisions carry more weight?
   1. I think anyone can review and share their thoughts. But I suspect that the people who will review will be asked to do so.
   2. Question: Is this platform for (1) people to review information in Mondo? (2) display the evidence we have for information? (3) both?
      1. I have thoughts depenswernding on the a


3. Is it usually one curator per decision, or should several people be able to make a decision on the same record?
   1. I think we will want to have several accept/reject per record, and the final answer (reject/approve) will be whatever consensus we get from reviewers/
```

### Where each point stands

| Point | Status |
|---|---|
| **Summary**: the evidence page doesn't show the synonym (X) anywhere but the title | Done: #6. The heading is the sentence ("“X” is an exact synonym of …"), and each "Supported by" box shows what the source asserts ("has exact synonym: X"). |
| **Summary**: make clear "accept/reject" means "I agree that X is a synonym for Mondo:1234" | Done: #15, [PR #27](https://github.com/monarch-initiative/mondo-evidence-browser/pull/27). The options read Agree / Disagree and spell out the sentence for each record. |
| **Home 0**: wording for more than synonyms; a tab per claim type | Done: a tab per claim type, #35. Each tab names "Value" and "Predicate" for its claim type (#36), with first-guess wording for curators to confirm. |
| **Home 1**: restate the statement under the title | Partly done: it now says curators sign claims off "to say whether they agree or disagree" ([PR #27](https://github.com/monarch-initiative/mondo-evidence-browser/pull/27)). Sabrina's "Proposed:" was left blank; her wording is still welcome. |
| **Home 2**: clearer names for "Value", "Predicate", "Claim type" | Partly done (#36): "Claim type" is now the tab, and each tab names the others its own way: Synonym / Synonym type, Parent term / Relation, Mapped term / Match type. These are first guesses; the wording is the curators' to confirm. |
| **Home 3**: what "candidates" means; put In Mondo / Candidates after the search box | Partly done: In Mondo / Candidate is now a filter after the search box (#35). What "candidate" means is open: #37, needs the discussion she mentions. |
| **Home 4**: showing "everything" (synonyms, x-refs, …) | Done for what mondo-ai produces: synonyms, subclass placements and mappings ([PR #46](https://github.com/monarch-initiative/mondo-evidence-browser/pull/46)), each checked against Mondo. |
| **Home 5**: the score explanation behind an "i" on the score column, with an easy summary | Done: #19, [PR #30](https://github.com/monarch-initiative/mondo-evidence-browser/pull/30). |
| **Search results 1**: links to OLS are very slow | Done: #38, [PR #42](https://github.com/monarch-initiative/mondo-evidence-browser/pull/42). Ids link straight to their source, not through bioregistry.io. |
| **Search results 2, 3**: unclear links; one "view this evidence" link per row | Done: #17, [PR #26](https://github.com/monarch-initiative/mondo-evidence-browser/pull/26). |
| **Search results 4**: remove "Score components" from the list | Done: #18, [PR #25](https://github.com/monarch-initiative/mondo-evidence-browser/pull/25). |
| **Search results**: what "new" in the review status means | Done: #20, [PR #32](https://github.com/monarch-initiative/mondo-evidence-browser/pull/32). The mark is dropped; hovering shows who signed off and when. |
| **Record page**: rename "history" to "review history" | Done: #14, [PR #22](https://github.com/monarch-initiative/mondo-evidence-browser/pull/22). |
| **Record page**: "Chloroma" is an exact synonym of myeloid sarcoma → supported by … | Done: #6, following her mockup (section 4, slide 1). |
| **Reviewing**: only review, or also propose? | Open question. |
| **Reviewing**: does the review status change the score? | Not today. An agreement now shows as a line of expert support (#43), but the score is mondo-ai's, from the packet, and does not count it. |
| **Reviewing**: what reviewing means; be clear what is approved | Done for the statement (#15). Agreeing with each support (section 4, slide 3) waits for the port. |
| **Reviewing**: one review per person, who can change their mind | Done: #16, [PR #28](https://github.com/monarch-initiative/mondo-evidence-browser/pull/28), with each curator's current review summed up on the record page ([PR #29](https://github.com/monarch-initiative/mondo-evidence-browser/pull/29)). |
| **Reviewing**: "Guideline or SOP" as a list of Mondo-approved SOPs | Open: #39. Needs the list of SOPs. |
| **Reviewing**: "perspective" from a list, or tied to the reviewer's ORCID | Done for both (#65): a reviewer profile linked to their ORCID, with a perspective from a list and specialties picked from Mondo. Each review records the profile as it was then, so the sign-off form no longer asks. Weighting a specialist's review in the score is later work, upstream in mondo-ai. |
| **Reviewing**: the list's quick review offers only accept/reject and rationale | Open: #41. The record page has every option. |
| **Reviewing**: a way to add evidence | Done (#44): "Add support" on the record page takes a PMID, shown as a "Reported in literature" box confirmed by the curator's ORCID. Papers only for now. |
| **Search**: the "x" doesn't clear the search | Done: #13, [PR #21](https://github.com/monarch-initiative/mondo-evidence-browser/pull/21). |
| **Search**: "amyotrophic lateral sclerosis" finds 3 terms, MONDO:0004976 finds nothing | Not a bug: the old packet store had no packets for MONDO:0004976. The SIEVE store has 12, which the browser shows. |
| **Question 2**: who can decide | Anyone with an ORCID can sign off when the deployment turns on open sign-off ([PR #11](https://github.com/monarch-initiative/mondo-evidence-browser/pull/11)); otherwise only curators in `config/agents.yaml`. |
| **Question 3**: several reviews per record, decided by consensus | Done: #16, [PR #28](https://github.com/monarch-initiative/mondo-evidence-browser/pull/28). If the current reviews agree, the status is that outcome; if they differ, Controversial. |

## 4. Sabrina Toro: the "Supported by" proposal (slides, 2026-11)

Sabrina's proposal for the record page, linked from her review as "Proposal:
evidence": [Google Slides](https://docs.google.com/presentation/d/1almBo6sj780D54lyLMyz4EN8w4VBJy6x3cTnZrV-oWg/edit?usp=sharing).
Three slides, each building on the last. The text of each slide, word for word:

**Slide 1: the statement and what supports it**

```text
“Seminoma of testis” is an exact synonym for testicular seminoma (MONDO:0003669)

Supported by:

Agree/Disagree

Disease ontology

testis seminoma DOID:5842

testis seminoma MONDO:0003669

exact synonym:Seminoma of testis

Orphanet

Testicular seminomatous germ cell tumor Orphanet:842

testis seminoma MONDO:0003669

exact synonym:Seminoma of testis

mapping

mapping

https://orcid.org/0000-0002-4142-7153

expert knowledge
```

Layout (our description): the statement as a sentence across the top, with
Agree/Disagree beside it. Under "Supported by:", one box per support. The Disease
Ontology and Orphanet boxes are each marked "mapping": the source term ⟷ the Mondo
term, and under the source term the synonym it carries ("exact
synonym:Seminoma of testis"). The last box is a curator's ORCID marked "expert
knowledge".

**Slide 2: adding support**

Slide 1, plus:

```text
PMID:123435

Reported in literature

Add support: PMID:12345

Confirmed by https://orcid.org/0000-0002-4142-7153
```

Layout (our description): "Add support: PMID:12345" under the statement, and a
new box at the bottom: the PMID, marked "Reported in literature", "Confirmed by"
the curator's ORCID.

**Slide 3: agreeing with each support**

Slide 2 with an empty "Add support: _ _ _ _ _ _ _", plus:

```text
Agree/Disagree with mapping, with the fact that it is an exact synonym

👍 / 👎

👍 / 👎

👍 / 👎

👍 / 👎
```

Layout (our description): four 👍 / 👎 marks in the Disease Ontology and Orphanet
boxes, next to the mapping and next to the exact synonym, so each can be agreed
with on its own.

**Sabrina's comments on the slides**, word for word:

```text
Sabrina Toro, 13 Nov: maybe this is mainly for internal curators
Sabrina Toro, 13 Nov (reply): example: we disagree with DO that their synonym is exact
```

### Where it stands

| Part | Status |
|---|---|
| The statement as a sentence with Agree/Disagree | Done. The heading follows her order, synonym first, with wording per predicate (#6); Agree/Disagree spell the statement out (#15). The Agree/Disagree sentences still put the term first. |
| "Supported by:" boxes, one per source, showing the mapping and the source's synonym | Done: #6. One box per evidence line: the source, which way and how strongly, what the line says, the source's record ⟷ the Mondo term, and what the source asserts; the rest under "Full evidence". |
| The curator's ORCID as "expert knowledge" support | Done (#43): a current Agree or Disagree shows as an Expert knowledge box under Supported by, with the ORCID and rationale. |
| "Add support" (a PMID, "Reported in literature", "Confirmed by" an ORCID) | Done (#44): the page shows the paper's title from PubMed as the PMID is typed; the paper can support or dispute; its curator can withdraw it, which stays on record. Shown only: not counted in the score. |
| 👍 / 👎 on the mapping and on the synonym, per source | Done (#45): each box has 👍 / 👎 on the mapping and on what the source asserts, with a tally, who voted and an optional note. Shown only: the score and the record's status are unchanged. |

## 5. Meeting with Sabrina: notes (2026-11)

Yasemin's notes from meeting Sabrina about the proposal, word for word:

```text
* On the page there isnt anywhere else the synonym - so the support looks quite confusing, dont know how it supports this
* Needs to agree whether it’s a synonym or if the evidence is correct - this needs to be very clear, if i agree that it is a synonym then it becomes part of the support (the ORCID ID) expert knowledge
* Should be able to add support, e.g., PMID, reported in literature and comfirmed by ORCID creator
* Agree or disagree that the mapping is correct between MONDO and source but also the term in the source and the synonym

	•		•	On the main page then it should be an I agree or I disagree with the statement
```

### Where it stands

| Note | Status |
|---|---|
| The synonym appears nowhere else on the page | Done: #6 (the heading and each box). |
| Agreeing that it is a synonym becomes part of the support (the ORCID, expert knowledge) | Done (#43): shown as a supporting Expert knowledge box; a Disagree shows as a disputing one. Not yet counted in the score. |
| Add support, e.g. a PMID, confirmed by the ORCID | Done (#44). Whether added papers should reach mondo-ai and count in the score is still open. |
| Agree or disagree with the mapping, and with the source term's synonym | Done (#45): one vote per curator per part of each support. Whether a disagreement should weaken the line in the score, or be reported to the source, is still open. |
| On the main page, "I agree" or "I disagree" with the statement | Done: #15, [PR #27](https://github.com/monarch-initiative/mondo-evidence-browser/pull/27). |

## 6. Decisions made

Settled while building on the instructions above, so they need not be reopened:

- **One current review per person per record.** A curator's new sign-off replaces
  their earlier one, which stays in the review history marked as replaced (#16).
- **Status by consensus.** Each curator's current review counts once. If they all
  agree, the status is that outcome; if they differ, Controversial. A deferral
  abstains, and a review given on an older record or score version does not count
  (#16).
- **Agree / Disagree is the wording; `accepted` / `rejected` stay the stored
  values,** so earlier decisions and the decisions repository need no change. The
  review status still reads Accepted / Rejected: it describes the record, not one
  person's view (#15).
- **The schema is the single source of truth for the UI.** Wording such as what
  Agree means lives in schema annotations (`browser_meaning`), not in UI code.
- **The browser reads mondo-ai's SIEVE profile store** and shows each packet's own
  score, recomputed from its rule to show the steps; the browser has no score rule of
  its own. Sign-offs follow their statement when record ids change.
