# Changelog

Major improvements to MCL, in plain language.

## Unreleased

- **Faster search, above all by date.** `mcl search` now picks the best matches first and looks up the meeting details and excerpt only for those, instead of for every match. With `--sort date` it starts at the newest meetings and stops once it has enough. This matters most for large archives and for archives on slow or network drives. A relevance search narrowed by client, speaker, attendee or date takes about as long as before. Results, order and scores are unchanged. Action needed: none.
