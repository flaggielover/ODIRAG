"""Components of :class:`app.policy_intelligence.extraction.PolicyFactExtractor`.

Internal: import the public names from ``app.policy_intelligence.extraction``.

patterns     regexes and lookup tables
values       titles, dates, numerals, periods (pure functions)
bodies       issuing bodies: names, level, region (pure functions)
subject      which policy the document is about
context      one document as the rules see it: text, spans, sentences, modality
binding      does a clause speak about the subject, another document, or neither
candidates   what a rule proposes: a candidate fact, or one dated statement
rules/       the rules, grouped by stage; each returns candidates and writes nothing
resolution   several statements of one thing: one value, or a conflict
stages       the ordered stages with the facts each one reads and writes
assembly     field priorities, and the only place that writes facts
"""
