# Private health journals

Signed-in accounts use `/health`; account navigation links health, settings,
and watch history. Legacy `/admin/fitness` routes remain compatible and use
exactly the same account ownership checks.

Each journal belongs to the authenticated account. Requests cannot select another
owner, including administrator requests. Profile updates, record edits/deletes,
and plan completion all use that owner. Health responses use `private, no-store`,
`noindex, nofollow`, and `no-referrer`. Health routes are excluded from request
statistics and the browser identifier script. Forms use POST rather than placing
personal fields in URLs if JavaScript is unavailable.

SQLite files use mode 0600; database files and SQLite sidecars are ignored by Git.
The application does not encrypt SQLite contents. Server operators can access
on-disk journals: restrict filesystem/backup access and use encrypted disks and
backups under the deployment's existing controls.

Regular accounts may enable activity-based access restrictions. Separate rolling
calendar-day windows define minimum endurance sessions and strength/cardio
sessions. Administrators cannot disable activity enforcement or their usage lock.
Their usage-lock start must remain within one hour of midnight and its end within
one hour of 05:00. Existing invalid administrator preferences fall back to the
mandatory default.

Birth information is stored as YYYY-MM only. Age is recalculated by month; no
exact birthday or permanently stored age is required. BMI reference bands are
shown for ages 20 and above, using CDC adult categories converted through height
squared. NICE waist/height references are population screening aids, not personal
prescriptions; the page explains limitations for children, older adults,
pregnancy, and BMI of 35 or more. Previews calculate locally and do not save until
the user submits. External references and exercise videos receive no profile parameters.
YouTube videos use privacy-enhanced embeds and load only after a playback-button
click. The player receives the site's origin as its required referrer, without
the health page path or query string. YouTube can process network/browser data
once the user loads a player; other outbound links suppress referrers.
