"""From which day a policy applies once later notices are taken into account (POL-2).

``tokens``      a document as units (sentences) of mentions, dates and plain wording;
``wording``     the words that speak of taking effect, of a change and of its limits;
``statements``  what one sentence can say about a policy, and how it can tie two of them;
``predicate``   the clauses about one policy, read in order;
``sentence``    which policies a sentence is about, what it says and how it ties them;
``reading``     a whole document: its sentences, lists, tables, title and signature;
``settlement``  one policy: which of the statements about it is the last one;
``network``     policies tied to each other, and the answer for one of them.

Nothing is read when a document is extracted: the texts are read when a knowledge base
is first asked, so callers that only extract facts are not affected.
"""
