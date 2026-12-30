# literature_search_plan fields

`literature_search_plan` takes `project` (registered project ID), `question` (at most 4000 characters) and `plan`:

| field | bounds | default |
|---|---|---|
| queries | 1-12 strings, at most 500 characters each | required |
| sources | distinct names from openalex, semantic_scholar, pubmed, europepmc, arxiv, crossref | all six |
| per_source_limit | 1-50 | 20 |
| snowball_rounds | 0-2 (openalex and semantic_scholar follow references and citations) | 0 |
| snowball_seeds | 1-20 top records followed per round | 10 |
| max_records | 1-400 kept after de-duplication | 200 |

Anything else in `plan` is refused. Contact email and API keys come only from the operator's environment, never from parameters.

Example:

    {"project": "demo", "question": "Does X reduce Y in Z?",
     "plan": {"queries": ["X Y Z randomized", "X reduces Y"], "sources": ["openalex", "pubmed", "europepmc"], "snowball_rounds": 1}}

Cost: up to queries x sources calls, plus seeds x snowball sources per round, within a 240 s deadline. Choose few precise queries; more queries add duplicates, not coverage.

Search tips: PubMed and Europe PMC take field terms and quotes; arXiv suits preprints in physics, maths and computer science; Europe PMC also indexes bioRxiv and medRxiv preprints; Crossref adds DOIs and venues but few abstracts.

The dossier stores: records (title, year, venue, DOI, PMID, arXiv, open-access link, preprint flag, abstract excerpt), the search log, counts and the limitations text. A note is written at Projects/<project>/Research/<dossier>.md.
