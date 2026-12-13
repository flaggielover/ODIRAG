# Policy intelligence

<p class="lede">"Is this rule still in force?" is the question users of official documents care
about most, and the one generic RAG handles worst. The policy intelligence module turns policy
texts into evidence-backed facts about identity, dates, validity and repeal. It is a Research
Preview, off by default.</p>

### The problem

Policies are issued, take effect, expire, are revised and are repealed, often by *another*
document. A page's publication date is not the issue date; "valid for three years" does not say
whether the last day counts; a newer notice may repeal an older one only in part. Text similarity
sees none of this.

### Why the usual approach falls short

The usual shortcuts ("newer law wins", ranking by issuer seniority, filling a missing effective
date with the publication date, letting a model guess a policy "has probably expired") each produce
confident answers that no document states.

### The ODIRAG design

**Facts with evidence and a status.** The extractor (`policy-facts-v2`) records document number,
issuers, issue, signing, release and promulgation dates, page publication time (kept apart),
effective date, validity period, level, jurisdiction, scope and relations. Every fact is one of:

- **stated**: written in the text, with document ID, character offsets and the quote;
- **derived**: computed by a named rule from stated facts (for example the validity window,
  start plus period minus one day, by rule `effective_plus_period`), and never promoted to stated;
- **unknown**: not written. A missing value stays missing.

**Identity and relations.** Identity is normalised title plus document number plus jurisdiction,
so same-titled notices from other regions or years differ. A relation (*repeals*, *revises*, *based
on*, *legal basis*) has a modality (definite, proposed, conditional, reported), a scope (whole or
partial) and a target (named, a distinct version, or unresolved). Only a stated repeal changes
another policy's status; an unresolved target never implies one.

::fig fig17

::fig fig18

**Status on a date** comes only from stated facts: not yet effective, within stated validity,
effective with no end stated, expired per validity, repealed per statement, repeal unresolved, or
unknown. Within 15 days of the end of a *derived* window the status is unknown, as the counting
convention is not stated. A repeal counts only if definite, whole, aimed at the same identity and
already effective.

::fig fig19

**Questions over time.** An as-of date comes from the question (a day, or a month as a range) or
the caller; "now" needs a reference date and never reads the system clock. When two sources state
different values, both are reported with evidence; only an explicit precedence statement resolves
a conflict, never issuer rank or date. The explanation cites a span for every premise, marks
derived values as estimated and says "not stated in the document" for gaps.

::fig fig20

<div class="verified" markdown="1">
<span class="callout-head">What was measured</span>
A development regression set of 25 synthetic cases with 44 expectations passes completely. These
cases were written together with the rules, so a perfect score is by construction: it shows the
rules behave as designed, not how accurate they are on real documents.
</div>

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
{OFF} `PolicyIntelligenceConfig.enabled` is false and the module is not wired into chat.
{LIMITED} No independent, human-annotated evaluation on real policy texts exists yet; the
end-inclusive counting convention for validity windows is not verified.
</div>
