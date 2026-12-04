# Blog translation statistics

The administrator dashboard's blog section shows counts and percentages by
requested translation language over 30 calendar days, including the current day.
Only public article requests are measured. Production administrator requests
remain excluded under the existing view-counter policy.

Language detection prefers `_x_tr_tl`, then the site's `lang` query parameter,
then an available `googtrans` cookie. Codes are validated and canonicalized;
unsupported display names fall back to the language code. Browser locale,
Accept-Language, IP address, account identity and user agent are not used to
infer translation language. Missing signals are recorded as `unknown`, which
does not imply Slovenian. Local browser translations may expose no signal.

Redis stores daily aggregate hashes at `blog:languages:<post_id>:<UTC date>`.
Fields contain only a language code or `unknown`, with aggregate request counts.
Each hash expires 31 days after its last increment; the dashboard filters exactly
30 calendar days and ignores future dates and deleted posts. Existing total and
unique-view statistics remain separate and unchanged. Percentages use only
requests measured after this feature was introduced; older requests are not
backfilled or assumed to be Slovenian. Dashboard snapshots refresh every
30 seconds under the existing cache policy.

These are request counters, not verified readers or unique visitors. A native
shared translation link and Google's subsequent source fetch can both count,
while a Google-cached translation may generate no new source request. Switching
language inside Google's toolbar is visible only if the resulting request
forwards the selected language. No extra browser tracking is introduced.
