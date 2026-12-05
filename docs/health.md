# Private health journals

Signed-in accounts use `/health`; account navigation links health, settings,
and watch history. Legacy `/admin/fitness` routes remain compatible and use
exactly the same account ownership checks.

Each journal belongs to the authenticated account. Requests cannot select another
owner, including administrator requests. Profile updates, record edits/deletes,
and plan completion all use that owner. Health responses use `private, no-store`,
`noindex, nofollow`, and `same-origin` referrer policy. Same-origin requests
include a referrer for HTTPS CSRF checks; external sites receive none. Health routes are excluded from request
statistics and the browser identifier script. Forms use POST rather than placing
personal fields in URLs if JavaScript is unavailable.

SQLite files use mode 0600; database files and SQLite sidecars are ignored by Git.
The application does not encrypt SQLite contents. Server operators can access
on-disk journals: restrict filesystem/backup access and use encrypted disks and
backups under the deployment's existing controls.

Regular accounts may enable activity-based access restrictions. Separate rolling
calendar-day windows define minimum endurance sessions and strength/cardio
sessions. Administrators cannot disable activity enforcement or their usage lock.
Administrators may persist stricter usage schedules, including 21:00–08:00.
Relaxations beyond the 00:00–05:00 default allow a start up to 01:00 and an end
as early as 04:00, and expire at midnight on the device-local calendar date when
saved. With mixed schedules, stricter boundaries persist: 21:00–04:00 reverts to
21:00–05:00. The browser also expires temporary settings without a page reload;
movie warnings use the schedule effective at the next lock. Without a valid
device time zone, saving uses Europe/Ljubljana. Undated legacy relaxations revert
to the default boundary while preserving stricter boundaries. Invalid schedules
fall back to the mandatory default. Restoring defaults clears temporary changes.
Equal administrator usage-lock times mean a full-day lock, including baselines
formed by extending nearly full-day schedules to include the default window.

Birth information is stored as YYYY-MM only. Age is recalculated by month; no
exact birthday or permanently stored age is required. BMI reference bands are
shown for ages 20 and above, using CDC adult categories converted through height
squared. The BMI chart shows the boundary nearest the latest displayed
measurement, plus boundaries crossed or approached closer than 5% of the
boundary value by the displayed history. The period and comparable-measurement filters apply to this
selection. BMI boundaries are not shown when adult age is unknown or under 20.
NICE waist/height references are population screening aids, not personal
prescriptions; the page explains limitations for children, older adults,
pregnancy, and BMI of 35 or more. Previews calculate locally and do not save until
the user submits. External references and exercise videos receive no profile parameters.
YouTube videos use privacy-enhanced embeds and load only after a playback-button
click. The player receives the site's origin as its required referrer, without
the health page path or query string. YouTube can process network/browser data
once the user loads a player; other outbound links suppress referrers.
