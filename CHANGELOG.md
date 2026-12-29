# Changelog

Major improvements to MCL, in plain language.

## Unreleased

- **One place that says what belongs in the project.** The Vision in [`STRATEGY.md`](STRATEGY.md) is rewritten around one job: efficient lookups in meetings. It says where MCL is today, where it is headed and what stays out, such as notes, documents, podcasts, chat threads and email. It keeps the ideas worth keeping from the older design principles, adoption path and non-goals, which are no longer separate sections. It ends with a test for accepting or resisting a change. Nothing in the tool changed. Action needed: none to keep using `mcl`. If you propose a change, check it against that test first.
- **Look up meetings from another computer without copying the index.** Optional `serve` and `lookup` commands exchange bounded matches, one card section or exact citations directly between paired computers of the same owner. The archive computer must be awake and reachable. Pairing grants access across clients. No action needed for local use; networking stays off. [Private setup and recovery](docs/private-lookup.md).

- **Faster search, above all by date.** `mcl search` now picks the best matches first and looks up the meeting details and excerpt only for those, instead of for every match. With `--sort date` it starts at the newest meetings and stops once it has enough. This matters most for large archives and for archives on slow or network drives. A relevance search narrowed by client, speaker, attendee or date takes about as long as before. Results, order and scores are unchanged. Action needed: none.
- **Update the index instead of rebuilding it.** `mcl build --update` redoes only the meetings that were added, changed or removed. Before, adding one meeting meant reading and indexing the whole archive again. The result matches a full build, and searches keep using the old index until the new one is complete. Action needed: replace `mcl build` with `mcl build --update` wherever you run it regularly. The first run still takes as long as a full build.
