# Administration

Day-to-day tasks of the administrators of a running ManuSpectrum. This page covers
accounts, restrictions (embargoes), abandoned workflows, updating the application and the
draft register of processing; PP-9 completes it with the rest of the operating procedures. Commands
run on the host from the repository checkout, as the service account; "the admin" is
the Django administration (`/<lang>/admin/`), which only staff and superusers reach.

## Accounts

There is no self-signup (`POST /<lang>/auth/signup` answers 404). An account exists
because an administrator created it. People ask for one through the contact page
(reason "Request an account"), which opens a pre-filled mail; nothing is stored.

### Create an account and invite the person

1. In the admin, Users, "Add user": user name, **e-mail address** (required, unique), first and
   last name and the groups the person needs. There is no password field: the account is
   created with an unusable password. Leave **Send the invitation now** ticked (the default)
   and save: the person receives a mail `[ManuSpectrum][Account] Your ManuSpectrum
   account` (English, then French) with a personal link, valid for a limited time. Staff and
   superuser rights are set on the change page afterwards, by a superuser (below).
2. To send the invitation again (lost mail, expired link), or when the box was unticked: in
   the Users list, tick the account and choose **Send invitation (account with no
   password)**. An account that is inactive, has no e-mail or already has a password is
   skipped with a message. A failed send is reported and counted (`AccountMailFailures`):
   fix the relay (`runbooks/application.md`), then send a new invitation.
3. The person opens the link, reads and accepts the terms of use (a required checkbox;
   the acceptance is stored with its date and the version of the terms), chooses a
   password (12 characters or more, upper and lower case, a digit and a symbol; common
   or similar passwords are refused), then sets up two-factor authentication with an
   authenticator application at `/<lang>/account/two-factor`.
4. An invitation never activated shows in the monthly report (below) after three months.

### Who can do what

Three roles. The rule lives in `manuspectrum/accounts/roles.py` and is enforced by the
server, not only by the forms.

| | Superuser | Site manager | Editor |
|---|---|---|---|
| Reaches the admin | yes | yes (staff status + group) | no |
| Creates and invites accounts | every account | ordinary accounts only | no |
| Edits first and last name, "Active" | every account | ordinary accounts only | no |
| Edits user name, e-mail address, last login, date joined | yes | no (set at creation only) | no |
| Grants a group | any | the assignable groups only | no |
| Grants staff or superuser status, direct permissions | yes | no | no |
| Sets or changes a password in the admin | yes | no | no |
| Resets two-factor, sends the enrolment link, copies the addresses | yes | no | no |
| Site announcements | yes | add, edit, delete | no |
| Restrictions (embargoes): end date | yes, beyond the maximum and without end date | shorten or extend (not past today), within the maximum | no |
| Terms acceptances, workflow cleanups | view | view | no |
| Groups, OAuth applications, Arches profiles, access attempts, every other admin page | yes | no | no |
| Arches data entry | through Arches groups | through Arches groups | through Arches groups |

- **Site manager** = the group **Site managers** (created by migration `0015`, an English
  identifier like Arches' own groups) **and** staff status. Both are granted by a superuser on
  the user's change page: the group alone opens no admin page, staff status alone grants
  nothing. Only a superuser appoints or removes a site manager.
- **Ordinary account**: not a superuser, not staff, not the visitors' system account
  `anonymous`, no direct permission and only assignable groups. Any other account (another
  manager, an administrator, the manager's own account) is read-only for a site manager:
  its change page shows the values without a Save button, and a change, a delete or a
  password change is refused (`403`). A site manager changes their own name or e-mail from
  their Arches profile, and their own password there or through the admin's « Change
  password » link (old password required).
- **Identity and dates** of an existing account (user name, e-mail address, last login, date
  joined) are read-only for a site manager: the e-mail receives invitations and password
  resets, and the dates drive the anonymisation. This is also why a site manager needs no view
  of the resource permissions an ordinary account may hold: it cannot redirect its mail.
- **Assignable groups**: the groups holding no Django permission beyond Arches' nodegroup
  permissions, except the Arches administrator roles (`System Administrator`, `Application
  Administrator`, `RDM Administrator`, `Mobile Project Administrator`) and `Site managers`.
  Today: `Resource Editor`, `Resource Reviewer`, `Resource Exporter`, `Crowdsource Editor`,
  `Graph Editor`, `Guest`. A group created later with any admin permission becomes
  superuser-only by itself. What each one unlocks in Arches:
  - `Resource Editor`: the resource editor (create, edit and delete records), the workflows
    (New Project, Import Biblissima), the bulk data manager (imports and edits), the Image
    Service Manager's create, edit and delete, and the XY renderer configurations;
  - `Resource Reviewer`: approves or rejects the provisional edits of other users, and edits
    without going through provisional edits; creates, edits and deletes in the Image Service
    Manager and the XY renderer configurations;
  - `Resource Exporter`: exports search results; the bulk data manager shows it the Excel
    exporters (with `Resource Editor`, which opens the bulk data manager);
  - `Graph Editor`: the graph designer: create, edit, publish and delete resource models, and
    the model configuration, summary configurations included;
  - `Crowdsource Editor`: read and write permission on the cards, without the resource editor
    pages;
  - `Guest`: read permission on the cards.
- **Passwords** are never set by a site manager: an account gets its first password from its
  invitation (« Send invitation » sends it again while the account has no password; a site
  manager's selection skips the accounts only a superuser manages, with a message); a lost
  password goes through the sign-in page's « forgot password » mail; a lost phone needs a
  superuser (two-factor reset, below).
- **Editors** are the Arches groups above; they never reach the admin.
- The permissions of the group come from migration `0015`; do not edit them in the admin.
  Reversing the migration leaves the group and its members in place; a change of its
  permissions is a new data migration.

### Image Service Manager

The Image Service Manager's save and delete actions answer only to `Resource Editor`,
`Resource Reviewer` and superusers; any other account gets a refusal, and the tool shows
« Request Failed ». The same rule applies to the manifest upload of the resource editor's
IIIF manifest widget, which then shows « An error occurred while creating the manifest. ».

### Workflows and data-management tools

Arches opens a tool page only for a holder of `view_plugin` on that tool, and lists a bulk data
manager module only for a holder of `view_etlmodule` on that module; a superuser holds both
everywhere. Behind the pages, Arches lets only `Resource Editor` write records, keep a
workflow's progress and run the bulk data manager. The grants (migration `0016`, `0021` for the measurement files workflow, `0025` for the analysis campaign workflow, and `0018` for
the Arches JSON importer) are the reference:

| Tool | Groups |
|---|---|
| Workflows launcher (`init-workflow`) | `Resource Editor` |
| New Project (`create-project-workflow`) | `Resource Editor` |
| Import Biblissima (`import-biblissima-workflow`) and its API (`api/biblissima/*`) | `Resource Editor` |
| Measurement files (`measurement-files-workflow`) and its API (`api/measurement-files/*`) | `Resource Editor` |
| Analysis campaign (`analysis-campaign-workflow`) and its API (`api/analysis-batches/*`) | `Resource Editor` |
| Bulk Data Manager (`bulk-data-manager`) | `Resource Editor` |
| Image Service Manager (`image-service-manager`) | open: everyone; create, edit, delete: `Resource Editor`, `Resource Reviewer` |
| Controlled List Manager (`controlled-list-manager`) | `RDM Administrator` (set by Arches) |
| XY renderer configurations (seeded presets: superusers only) | open: everyone; create, edit, delete: `Resource Editor`, `Resource Reviewer` |
| Model configuration: relatable nodes, summary configurations | `Graph Editor` |

| Bulk data manager module | Shown to |
|---|---|
| Imports: branch Excel, tile Excel, single CSV, JSON-LD, Arches JSON | `Resource Editor` |
| Edits: replace, trim, case, concept, migrate to reference | `Resource Editor` |
| Exports: branch Excel, tile Excel | `Resource Exporter` |
| Deletion | superusers only |

- The Biblissima API routes that write into an existing record (link to a project, add an alternative name, create
  inside a project) also apply Arches' per-record rules: edit on the project or record written, read on the record
  linked; what the user may not edit or read is refused. The duplicate check searches only the models the import creates.
- A person combines groups: a modeller or an administrator who also produces data is given
  `Resource Editor` too, as Arches reserves resource editing to that group; the export modules
  appear to a member of both `Resource Editor` (who opens the bulk data manager) and
  `Resource Exporter`.
- « Shown to » is what the bulk data manager lists. Arches does not check `view_etlmodule`
  again when a module runs: any `Resource Editor` can still run the deletion module or an
  exporter by a direct request.
- The bulk data manager's exports read the database directly: they ignore embargoes and
  nodegroup restrictions. Grant `Resource Exporter` to trusted accounts only.
- Do not edit these grants in the admin; a change is a new data migration. A new workflow (a
  file in `manuspectrum/workflows/`) needs a migration that registers it and grants it to
  `Resource Editor`; `tests/test_workflow_plugin_access.py` fails until it exists.
- `migrate-to-reference-datatype` is registered by hand (`manage.py etl_module register`);
  registered after `0016` has run, it needs a new data migration for its grant, and until then
  it shows to superusers only.

### Two-factor authentication

- TOTP, with any authenticator application. Enrolment is self-service at
  `/<lang>/account/two-factor`.
- Rollout order (`README.md`, "Upgrading"): deploy with `FORCE_TWO_FACTOR_AUTHENTICATION=false`
  in `.env`, the administrators enrol, then set `true` and recreate `web`. With `true`, a
  sign-in without a second factor is refused by Arches, and the project middleware keeps any
  signed-in account that has no secret on `account/two-factor` (page navigations are
  redirected there, every other request is refused with 403), so a newly invited person
  enrols right after activating and nobody uses the site without a second factor. An
  account that existed before the switch and never enrolled cannot sign in: select it and run **Send the two-factor
  enrolment link (superuser)** (below), which mails it the enrolment link (**Reset** skips
  accounts that hold no secret).
- **Lost phone.** After checking the person's identity by another channel, a superuser
  opens the admin, Users, ticks the account and chooses **Reset two-factor
  authentication (superuser)** (only superusers can; the same actions are on the Arches profile
  pages, reached from the link on the User page). The list shows the **Two-factor
  authentication** column and filter, the User page an « Account » section. The action clears the secret and mails
  the person a personal link (`account/two-factor/reset/...`, valid 24 hours, single use):
  they type their password, scan the new QR code, confirm one code and are signed in. A
  wrong password counts as a failed sign-in (lockout). **Send the two-factor enrolment link
  (superuser)** mails the link again to the selected accounts that hold no secret (lost
  mail, expired link). An account without an address or inactive gets no mail: the action
  says so.
- **New `SECRET_KEY`.** Every stored secret becomes unreadable. Clear them all before `web`
  serves sign-ins on the new key, in the same maintenance window, never afterwards: the
  rotation procedure of `SECRETS.md` does it with only PostgreSQL running. Once the stack is
  up, select every active account in the Users list and run **Send the two-factor enrolment
  link (superuser)**: every person gets their link. Rotate when the working hours allow, since
  those who do not follow their link stay locked out until they do (re-send it as needed).
- An OAuth2 application with the password grant signs a user in at `o/token/` with a password
  alone, whatever `FORCE_TWO_FACTOR_AUTHENTICATION` says. System check `manuspectrum.W004`
  (run by `migrate`) warns when one exists; add "no OAuth2 application with the password
  grant" to the production checklist.
- Arches' own 2FA settings and reset routes are refused at the edge; enrolment and resets go
  through the project pages above, and no mail comes from Arches' routes.
- The secrets are encrypted with `SECRET_KEY`: a new key makes everyone re-enrol
  (`SECRETS.md`).
- Upgrading Arches or Django keeps every password hash valid (Django's, Argon2 first, PBKDF2
  still read; Django may rehash one at its next sign-in) and changes none of the two-factor
  secrets (Arches' field, in the form its sign-in step
  reads); tests fail if either drifts. Keep `argon2-cffi` installed wherever these hashes are
  read, a plain Arches install included.

### Unlock a locked account

Five failed sign-ins lock one account from one address for 15 minutes; the account stays
usable from another address. A user usually just waits. To unlock at once:

```bash
make -C deploy manage ARGS="axes_reset_username <username>"
```

or delete the row in the admin, "Access attempts". `LoginLockouts` warns above five locks in
an hour (`runbooks/application.md`).

### Terms of use

The terms are `manuspectrum/templates/views/pages/terms.htm` and their French catalogue
entries. Changing them:

1. Edit the English template and the French entries (`makemessages`, translate, `compilemessages`;
   `CLAUDE.md`, "Internationalization").
2. `tests/test_about_pages.TermsDigestTests` fails until `TERMS_DIGEST` in
   `manuspectrum/accounts/terms.py` is updated.
3. A change of substance: bump `TERMS_VERSION` too. Every signed-in user is then sent to
   the acceptance page at the next sign-in. A typo fix: update `TERMS_DIGEST` only, nobody is
   asked again.

The admin lists each acceptance (user, version, date) under "Terms acceptances". No mail is
sent when the terms change: acceptance at the next sign-in is the record, and someone who does
not sign in again does not use the service under the new terms.

### Privacy policy

The privacy policy (`manuspectrum/templates/views/pages/privacy.htm`) is information, not
something users accept: the processing rests on the public-interest mission, not on consent.
Changing it:

- Wording, a clarification, a corrected address: edit the page and its French entries, nothing
  else.
- A change of substance (a new purpose, a new recipient, a new third-party service, a transfer
  outside the European Union, a longer retention): the people concerned are told actively
  (GDPR art. 12-14, transparency). The application sends nothing itself: the administrator
  writes one mail from the shared project mailbox, with every active account in blind copy.
  Note the date and the change in the register below.

To get the addresses (superusers only, nothing to install):

1. Sign in, open the Django administration, then **Users**.
2. Tick the box at the top of the list to select the users of the page, then click
   **Select all N users** to take every page.
3. In the **Action** menu choose **Copy the e-mail addresses**, then click **Go**.
4. The page shows how many addresses it holds and, below, how many selected users were left
   out (inactive, no e-mail address, anonymised). Click **Copy**.
5. In the shared project mailbox, write a new message and paste the addresses in the **Bcc**
   field, never in To or Cc (the recipients must not see one another). Put the project
   address in To.
6. Paste the message below, adapt it, send it.

Message to adapt:

```text
Subject: ManuSpectrum: our privacy policy changes

Hello,

On <date>, the privacy policy of ManuSpectrum changes: <what changes, in one or two
sentences>. This takes effect from <date>.

The full text is at https://<site>/en/about/privacy. For any question, write to
<contact address>.

The ManuSpectrum team

---

Objet : ManuSpectrum : notre politique de confidentialité change

Bonjour,

Le <date>, la politique de confidentialité de ManuSpectrum change : <ce qui change, en une
ou deux phrases>. Elle s'applique à partir du <date>.

Le texte complet est sur https://<site>/fr/about/privacy. Pour toute question, écrivez à
<adresse de contact>.

L'équipe ManuSpectrum
```

### Inactive accounts

The monthly report (`OBSERVABILITY.md`) has an "Comptes inactifs" section: the active accounts
(not `anonymous`) with no sign-in for 12 months, and those that never signed in 3 months after
they were created (an invitation never activated counts there), with user name, last sign-in
or "jamais", and creation date. At 12 months nothing is done automatically: deactivating an
account is a decision of the project owner, taken by hand in the admin (untick "Active").
Deactivating an account (the user's page, or any save that turns "Active" off) mails the
user at once (`[ManuSpectrum][Account] Your account has been deactivated`, English then
French, only when the account has an e-mail address): the deactivation date, a link to the
contact page (`?reason=reactivation`) to ask for a reactivation, and the date the account
will be anonymised unless it is reactivated and used. That date is the end of the retention
period below, or 30 days after the deactivation when the account is already inside the notice
window (the deactivation mail is then its anonymisation notice). A superuser is told the
administrators decide instead. A bulk change by SQL or `QuerySet.update()` sends nothing;
the anonymisation itself sends no deactivation mail. Reactivating sends nothing.

At 24 months without a sign-in (`ACCOUNT_RETENTION_MONTHS`; a never-used account counts from
its creation) an account is **anonymised** by the daily pass (04:30 Europe/Paris), after one
notice mailed 30 days before (`ACCOUNT_RETENTION_NOTICE_DAYS`). A sign-in after the notice
cancels it. Anonymising never deletes: first and last name and e-mail are cleared, the user
name becomes `former-user-<id>`, the password is unusable, the two-factor secret and phone
are cleared, the account is deactivated, its sessions and sign-in records are removed, and in
the edit history the e-mail is erased while the name stays as contribution credit; the admin history
(`django_admin_log`) of the user object shows the new `former-user-<id>` name.
Permissions, groups, accepted terms and Person resources stay. The `ms_account_retention`
ledger keeps the user id and the dates, no personal data.

Superusers are warned and listed once in the administrators' summary (`ALERT_EMAILS`), and
are never anonymised by the pass: the decision is human. The monthly report counts the
accounts anonymised in the month.

- **Dry run.** `make -C deploy manage ARGS="anonymise_inactive_accounts"` lists, by user id,
  the notices and anonymisations the pass would make and writes and sends nothing; `--apply`
  runs the pass.
- **Notices.** A notice counts as sent only when it reached someone, or nobody had an address
  to write to. When every send failed, the next pass sends it again, and the 7-day (workflow)
  or 30-day (account) delay starts from that new notice. A pass runs only at its hour, up to
  two hours late: after a stop over that hour, beat does not catch it up and the next night
  runs it. This holds for the three daily passes.
- Alerts: `AccountRetentionFailures`, `AccountRetentionStale`.

## Shared records

Documents, components, places, persons and groups are shared records: everyone sees them, and who may
edit them follows the group rights of the model. They carry no per-record permission, of any kind
(`No Access`, view, change, delete), and no account is an exception, a superuser included.
`SHARED_RECORD_GRAPH_SLUGS` in `settings.py` lists the models (graph slugs).

- **Refused.** In the record's « Manage Permissions » tab, an « Apply » that asks for any permission on a
  shared record is refused whole: a middleware answers 403 before Arches' view runs, the tab shows the reason
  as a red alert, nothing is removed and nothing is stored. `assign_perm` refuses a grant on one shared
  record and leaves shared records out of a list or QuerySet; a `pre_save` receiver refuses any other
  single-row write. A new account is not given `No Access` on shared records.
- **Never refused.** Removing a grant.
- **Older grants.** A `No Access` grant, or a grant without view, written before the rule, or by
  `bulk_create` or SQL (which no receiver sees), keeps hiding the record from the user, or the members of
  the user group, it names until it is lifted. System check `manuspectrum.W006`, shown by `migrate` and `check --database default`, counts
  such records and names the first five. Lift each grant in the record's « Manage Permissions » tab
  (untick every box, then « Apply ») or with Arches' `remove_perm`; nothing is removed automatically.
- **The tab's alert** comes from a project copy of Arches' tab script
  (`media/js/views/resource/permissions-manager.js`); a test fails at an Arches upgrade when the core
  file changed and says what to redo.
- **Terms of use.** Rule 6 states that these records cannot be restricted.

## Restrictions (embargoes)

A restriction is an Arches permission; the **Embargo** record in the admin carries its end
date and its history. Restrictions are temporary by construction: 12 months at most (`EMBARGO_MAX_MONTHS`)
unless an administrator records an exception (below).

- **Restricting.** In the resource's permission manager (Arches), set **No Access** for the
  user `anonymous` or the group Guest; the same setting for any other user or group is not a
  restriction here. The Embargo row is created as soon as the permissions are saved; its date
  is then set in the admin, under Embargoes.
- **Date.** The daily pass (06:00 Europe/Paris) records every restriction it finds without an
  Embargo row and dates it at the detection day plus 12 months (events `detected`, then
  `dated` by nobody); open Embargoes in the admin and edit "Ends on" (the last day of the
  restriction) to shorten it. It is lifted the day after at 06:00. An end date must be at least
  7 days after today, for every administrator, superusers included: each lift follows its final
  notice by 7 days. When a restriction would end without that notice (a pass missed, a mail
  that failed, a database restored or loaded), the daily pass moves its end 7 days on (history:
  « End date set », by nobody, old and new end), sends the notice, which says the date was
  moved, and lifts it after the new date; the dry run lists such rows as « would be re-dated
  for a final notice ». After moving data between hosts without the `ms_embargo`
  table, the first pass therefore dates every restriction it finds at its own detection day
  + 12 months: review the list and shorten what must end sooner.
  Notices go to the resource creator and the user who set the restriction at 30 and 7 days
  before and on the day it becomes public, with a summary to `ALERT_EMAILS`.
- **No end date.** An exception only a superuser can record (clear "Ends on"; it is logged as
  `undated`). Such a restriction is never lifted automatically. The list filter "End date",
  value "No end date", shows them and the monthly report counts them.
- **Extend.** Administrators only, in the admin: edit "Ends on", or tick embargoes and choose
  "Extend the end date by 3, 6 or 12 months". Beyond the maximum duration only a superuser can
  set the date. Each change is recorded: who, when, from and to.
- **History.** Open the embargo: the inline "events" list every change, and "Notices sent"
  the notices already mailed. When `AccountMailFailures` persists, check this history: rows
  whose final notice cannot be delivered are re-dated every day and never lifted until a
  notice gets through.
- **Rehearsal / by hand.** `make -C deploy manage ARGS="release_expired_embargoes"` lists what
  the pass would do (dry run); `--apply` runs it as the beat task does.
- Alerts: `EmbargoLiftFailures`, `EmbargoOverdue`, `EmbargoPassStale` (`runbooks/application.md`,
  `runbooks/celery.md`). `release_expired_embargoes --as-of YYYY-MM-DD` runs the pass as if it
  were 06:00 Paris that day (rehearsal: an end date cannot be set in the past). `--as-of` with
  `--apply` (here and in `anonymise_inactive_accounts`) is refused when `DEPLOY_ENVIRONMENT` is
  `production`; the dry run stays allowed.

## Search exports by visitors

The search page offers an export of the results. Arches 8.1.5 (`views/search.py`,
`export_results`) decides between the immediate export and the Celery export from the
`total` query parameter sent by the client. A visitor without an account who sends
`total=0`, or none, therefore gets an export of every resource they may read, built in
the web worker: on the rehearsal VM a full `tilecsv` export ran about two minutes, nginx
answered 504 at 120 s and the gunicorn thread worked on until the build ended. The
project accepts this and does not override the Arches route. The setting
`RESTRICT_CELERY_EXPORT_FOR_ANONYMOUS_USER = True` only refuses the Celery path to a
visitor; it does not stop the immediate one.

Who may call it. `export_results` is behind `@group_required("Resource Exporter")`
(`views/search.py`), and the `anonymous` user is a member of that group (Arches
migration `8010_export_permissions` added every user to it). The project keeps this on
purpose: visitors may export small searches. If abuse ever requires it, removing
`anonymous` from the « Resource Exporter » group in the Django admin closes the route
for visitors (Arches' own mechanism, reversible by adding the user back). Signed-in
curators are unaffected as long as they stay in the group.

The API route `api_export_results` (`views/api/search.py`) has no group check, always
builds in the request and answers GeoJSON only when the total is within the limit.
nginx refuses it without a Django session cookie, but a forged cookie passes: that is a
filter against robots, not a barrier.

What bounds it:

- nginx allows one export at a time per address (`limit_conn export_conn 1`) and six per
  minute (`limit_req zone=search_export`) on `/{en,fr}/search/export_results` and
  `/{en,fr}/api/search/export_results`.
- PostgreSQL stops any statement of the web service after 60 s (`PG_STATEMENT_TIMEOUT_MS`).
- The bound is per address, not global: N addresses hold N gunicorn threads for the
  length of a build, and the service has 5 workers x 4 threads = 20. Beyond that the
  other requests queue.

The alert `SearchExportSlow` (warning, `runbooks/site.md`) fires when three or more
exports took more than 60 seconds within 64 hours. The runbook shows how to find the
addresses in the access log and how to block one at the host firewall.

The real fix is a server-side count in Arches that routes large exports to Celery whatever
the client sends. It is not done here: no upstream issue is opened and the core route is
not overridden.

## Very linked resources

Arches loads every relation of a resource at once in three places: the related resources
graph of the search, « load all » in a report's related resources, and the related
resources summary of the report API (new-style reports, the workflow summary step). With
Arches' default of 10,000, a resource with about 1,650 relations froze the browser tab on
the graph: its layout and search grow with the square of the number of relations.

`RELATED_RESOURCES_EXPORT_LIMIT` in `.env` caps those three lists (500 by default). Beyond
the cap Arches keeps that many relations, in no guaranteed order, and says nothing: a report
lists at most that many relations per model (Arches 8.1.5 has no working « Load more » on the
report; an upstream fix is proposed). Search exports and ETL modules never read this value.
To change it, edit `.env` and run `make -C deploy up` (web reads it at start); a value that is not a whole number above 0
stops web from starting.

## Explorer APIs: page only

The Analysis Explorer's internal APIs (`/{lang}/api/explorer/*` except `export`, `series.csv`,
`events.csv`, `events.geojson` and the manifest, and `/api/spectrum-preview/*`) serve the
Explorer page, not other programs. `EXPLORER_UI_ONLY` in `.env` has three modes:

- `enforce` (the default of the deployment): a request that is not the page's own `fetch()`
  (`Sec-Fetch-Site: same-origin` and `Sec-Fetch-Mode: cors`) gets a 403 with a link to « Reuse
  the data » (`/{lang}/about/data`). A browser sending no Fetch Metadata is answered when its
  `Referer` is a page of this site.
- `observe`: answered, and counted as `observed` in `manuspectrum_explorer_ui_checks_total`.
- `off`: no check, no count.

Any other value stops web from starting. Change it in `.env`, then `make -C deploy up`. The
per-address request budget and how to raise it before an event are in
`deploy/runbooks/explorer.md`.

## Data Lab: Mirador viewer

`EXPLORER_MIRADOR_URL` in `.env` is the Mirador viewer that the Data Lab's « Open in Mirador »
links open, with `?manifest=` (a manifest) or `?iiif-content=` (a zone). Empty (the default)
hides the button. Only an absolute `https://` address is accepted, without credentials; anything
else stops web from starting. The value for the CRC plugin's demo is
`https://crc-centre-recherche-conservation.github.io/mirador-xyviewer/`, to set once that demo
reads `?manifest=`. To change it, set `env_explorer_mirador_url` in the inventory (or edit `.env`),
run Ansible, then `make -C deploy up`.

## Google Search Console

To verify the site, add a URL-prefix property, choose the « HTML tag » method and copy the
`content` value of the `<meta name="google-site-verification">` tag it shows. Set it as
`env_google_site_verification` in the inventory (`GOOGLE_SITE_VERIFICATION` in `.env`), run
Ansible, then `make -C deploy up`, and click Verify. Empty means no tag; a value with anything
but letters, digits, `-` and `_` stops web from starting.

## Abandoned workflows

An open workflow run with no activity for 90 days (`WORKFLOW_CLEANUP_AFTER_DAYS`) is cleaned
daily at 03:30 Europe/Paris, after two notices at 21 and 7 days before. Only what the run
created and nothing else touches (still a draft, unmodified elsewhere, unlinked) is deleted;
completed workflows are never touched.

- **Ledger.** The admin, "Workflow cleanups": last activity, notices sent, cleaned on,
  resources deleted and kept. No user is stored in it.
- **Dry run.** `make -C deploy manage ARGS="prune_workflow_history"` lists the runs that would
  be noticed and cleaned and the resources it would delete and keep, and writes and sends
  nothing. `--apply` runs the pass; `--workflow <id>` restricts it to one run.
- **After a long outage or a restore.** A run found already past its delay gets both notices
  (21 and 7 days) the same day and is cleaned 7 days later. After `restore` or `load-snapshot`
  the pending notices are voided: the first pass after it only sends notices, and the dry run
  shows who will be warned.
- Alerts: `WorkflowCleanupFailures`, `WorkflowCleanupStale`.

## Measurement files

The measurement-files batch server (upload, conversion and matching in the background) keeps the
uploaded bytes of a run in `measurement-staging/` under the media root. Nothing there is served
(nginx refuses `/files/measurement-staging/`) and the backups leave it out: it is rebuilt by
sending the files again.

- **Daily purge.** Beat runs `manuspectrum.measurement_staging_purge` at 05:15 Europe/Paris and
  removes the staging of runs untouched for 30 days (`MEASUREMENT_STAGING_DAYS`), their rows and
  any orphan stored name. A run that still holds a prepared item, or one whose write can be
  retried, keeps its staging for 60 days; later the writer answers `bytes_missing` and the files
  are sent again. Written data is never touched.
- **Dry run.** `make -C deploy manage ARGS="purge_measurement_staging"` lists what the pass would
  remove and writes nothing; `--apply` runs it.
- **Convert the raw files of a Document.** `make -C deploy manage ARGS="convert_raw_files
  --document <uuid> --user <name>"` is a dry run; `--apply` writes the converted files and their
  descriptions as that user (who needs edit rights on the Document). `--project <uuid>` restricts it
  to one Project's Analyses.
- **Undo a batch.** A signed-in Resource Editor who created the run posts to
  `/api/measurement-files/runs/<run uuid>/undo` (the run's creator only; everyone else gets a 404). It
  removes only the additions of that run that are still unchanged and keeps the rest. It is refused
  while the batch prepares or writes (stop it first); an undo that failed on some Analyses leaves the
  run `undoing`, and posting the same URL again retries those Analyses.
- Alerts: `MeasurementPurgeStale`, and `CeleryTaskFailures` for the task.

### Measurement files workflow

The screens are the workflow « Measurement files » (slug `measurement-files-workflow`, group
« Measurement data » of the workflows page). Resource Editors can open it (`view_plugin`, migration
0016 pattern); a run is seen only by its creator. « Delete » on a batch removes only the tiles the batch
added and that are unchanged; a tile edited since is kept and reported, and nothing is removed while the
batch is writing. The uploaded bytes stay in the staging area for 30 days (daily purge above).

### Analysis campaign workflow

The screens are the workflow « Analysis campaign » (slug `analysis-campaign-workflow`, same group of
the workflows page; migration 0025 registers it and grants `view_plugin` to `Resource Editor`).
A campaign run is seen only by its creator, like a measurement batch, and shares its staging area and
daily purge. The cleanup of abandoned workflows and the monthly report know it by its slug. « Delete »
acts on what the write journalled: a resource the campaign created is deleted unless something was
added to it, it was published, or another record refers to it; a tile it added to an existing record
is removed if unchanged; a field it filled is emptied if it still holds the written value. What is kept
is listed with its reason. A reviewer (`Resource Reviewer`) can publish what a run created from its summary.

- **Who.** `Resource Editor` opens the workflow and calls the API (`view_plugin` through migration 0025; every
  view of `api/analysis-batches/` is limited to a run's creator). The table to fill in is
  `GET /api/analysis-batches/runs/<run uuid>/workbook`, an `.xlsx` attachment served `private, no-store` while the run is collecting or
  in review (409 otherwise).
- **Staging purge.** The same daily pass (05:15, `purge_measurement_staging [--apply]`, `MEASUREMENT_STAGING_DAYS`)
  covers campaign runs; it also removes the Document manifest a purged run started and no tile names.
- **Settings** (`settings.py`, no environment variable):
  - `ANALYSIS_IMAGE_MAX_BYTES` (100 MB): largest image accepted, see below.
  - `ANALYSIS_BATCH_BULK_WRITE` (`True`): the writer inserts the tiles of the resources it creates in bulk; `False`
    saves each with `Tile.save`, the slower reference path.
  - `MEASUREMENT_*` (file size, files and bytes per request and per run, ZIP size, staging days) bound the
    deposit of files, as for measurement files; a campaign takes at most 500 files and, through
    `ANALYSIS_BATCH_MAX_RUN_BYTES`, 1 GB per run (500 MB for a measurement-files run).

#### Images of a campaign

- **What is public, and when.** The images of the Document and of the analyses are published on the image
  server (Arches' Image Service Manager, one manifest per analysis) while the campaign is written, and are public from
  then on: the embargo of an analysis does not cover its manifest. A row whose images fail stays written without
  them, with the error shown; the workflow's retry action publishes them again.
- **Staging disk.** The uploaded images sit in `MEDIA_ROOT/measurement-staging/` until the campaign is written and
  for 30 days after (`MEASUREMENT_STAGING_DAYS`, daily purge above). The purge keeps the rows of a run that holds written
  or kept rows, so the summary and « Delete » still work; only the bytes go. Size the disk for the deposit cap, 1 GB
  per campaign, times the campaigns of a month.
- **Per-image cap.** `ANALYSIS_IMAGE_MAX_BYTES` (100 MB, in `settings.py`) refuses a larger image with
  `image_too_large`; nginx's `client_max_body_size 100m` on the upload routes is the same figure, so raising one
  without the other changes nothing.
- **What « Delete » removes.** For each analysis it created, the manifest, its `File` rows and the stored bytes under
  `uploadedfiles/`. It keeps a manifest whose canvas carries an annotation (`manifest_annotated`), that another tile
  names (`kept_linked`) or whose canvases changed since (`kept_modified`), and lists it. The Document's own manifest,
  made at the Document step, is removed only when no tile names it.
- **Cantaloupe's cache.** Cantaloupe keeps derivative tiles for 30 days
  (`CANTALOUPE_CACHE_SERVER_DERIVATIVE_TTL_SECONDS`) in the `ms_cantaloupe_cache` volume, so a removed image can still
  be served from it until it expires. The admin API is disabled in `compose.yaml`
  (`CANTALOUPE_ENDPOINT_ADMIN_ENABLED=false`), so there is no purge call and a restart does not empty the cache. To
  clear it by hand, as the restore does: `docker compose run --rm --no-deps -T --entrypoint sh cantaloupe -c 'find
  /var/cache/cantaloupe -mindepth 1 -delete'` from the compose directory, then `make -C deploy restart`.
- **Monitoring.** `manuspectrum_analysis_images_total{outcome}` (`published`, `failed`, `removed`, `kept`); no alert
  reads it yet.

## Annotation zone frames

A zone of an annotation (IIIF viewer, Data Lab) is stored in the units of the image
it was drawn on; since release 1.1.0 each zone carries that frame (`msUnit`,
`msImageWidth`, `msImageHeight`, `msFrame`). Zones saved before it are stamped by a command, never
at read time. `msFrame` is `browser`, `read` or `import-legacy` (measured) or `estimated` (assumed:
from the registered manifest's canvas size when the image host refuses this server, or, for a zone
the Biblissima import writes, from the canvas size Biblissima gives when the host refuses or cannot
be reached).

- **Count.** `make -C deploy manage ARGS="annotation_frames check"` prints the zones per state
  (also the gauge `manuspectrum_annotation_zones`), the images of the unstamped ones and the
  malformed annotation values (tile, node, reason: `features` is not a list, a feature `id` is not
  a UUID, or the tile data is not an object; the first 50, then the total). Arches' IIIF viewer
  annotations and manifest manager fail while one exists. Repair: the card may not open a value whose
  `features` is not a list; correct the stored value (`make -C deploy manage ARGS="shell"`) or delete
  the annotation from the resource, then run `check` again. It reads the database only.
- **Dry run.** `make -C deploy manage ARGS="annotation_frames stamp"` reads a fresh info.json of
  each image service, at most once per service per run (throttled per host): a description this
  server read within the last hour (`IIIF_IMAGE_INFO_STAMP_MAX_AGE`) is reused, an older one is read
  again, and a host noted as refusing or down is not asked until that note expires. It lists what
  it would stamp and the services it could not read, and writes nothing.
- **Stamp.** `make -C deploy manage ARGS="annotation_frames stamp --apply --journal /srv/media/annotation-frames-YYYYMMDD.jsonl"`.
  The journal is required, must be a new file in a directory the container can write (the media
  directory; `/tmp` is lost with the container), and is created before anything is read. Keep it:
  it records every changed zone. The command writes the tiles directly (no edit log, no indexing), then
  prints the reminder to run `make -C deploy manage ARGS="es reindex_database"`. `--service URL`
  restricts it to one image service, `--batch N` sets the tiles per transaction.
  A host that fails once is skipped for a while, so the command reads the unavailable services again
  (`--retries N`, default 2; each wait lasts about two minutes, and Ctrl-C during one stops the
  retrying and keeps what is written); run `annotation_frames check` afterwards, and if zones remain
  unstamped because a host was unavailable, run `stamp --apply` again later with a new journal.
- **Undo.** `make -C deploy manage ARGS="annotation_frames unstamp --journal PATH"` (dry run), then
  with `--apply`, then reindex. A zone edited since (properties, canvas or geometry) is listed and left alone.

- **Verify.** `make -C deploy manage ARGS="annotation_frames verify [--service URL | --host HOSTNAME]"`
  compares the stored frame of every stamped zone with the live one of its image service (one
  image-description read per service) and lists, per host, the services that are the same, different, refused
  (the host answers this server with a refusal), unreadable or `import-legacy`. Dry by default, it exits
  non-zero when a service is different or unreadable (a run where a host was down is not a pass). For a refused
  host (Gallica), `verify --refused-out DIR` writes one console script per origin (scheme, host and port): open a
  tab on the origin the command names, paste the script in the browser console (it reads each `info.json` at one
  per second and copies a JSON), save the copy to a file and run `verify --frames FILE`. With
  `--apply --journal PATH` the only write is a requalification: an `estimated` stamp equal to the measure becomes
  `browser` or `read`.
- **Rebase.** `rebase --service URL | --host HOSTNAME [--frames FILE] [--resize] [--since YYYY-MM-DD]` carries the
  stored geometry of the zones whose stamp differs from the live frame to that frame (dry run by default;
  `--apply --journal PATH`; reindex after). `--resize` also moves zones whose image changed size with its aspect
  kept (without `--resize` such a zone is listed « same aspect: give --resize »; another aspect is listed « redraw »).
  An `estimated` zone is never moved without `--since`, the day the host changed: then only a zone that existed
  unchanged before that day moves, and a zone drawn or moved since is listed for review. A tile of a resource whose
  creation is logged from that day on (a CSV business-data import) counts as drawn since. `--zone TILE:FEATURE`
  (repeatable) moves only the named zones, whatever their stamp source and without `--since`; the other zones are not
  touched. An `import-legacy` zone is counted apart and never moved. The dry run lists the zone ids per reason.
- **Relabel.** `relabel --service URL --zone TILE:FEATURE [--zone …] [--frames FILE]` gives the named zones the live
  frame and leaves their geometry alone, for a zone drawn after the change that carries the old frame (same
  `--apply --journal PATH`).

### An image host changed

A host re-tiled or re-encoded its images (or the platform's own images were re-encoded, JP2, #373): its zones
drawn before the change are in the old frame.

1. `annotation_frames verify` (for a refused host, `verify --refused-out DIR`, run the script in a tab of that
   host, then `verify --frames FILE`).
2. For a refused host, make new zones right: set the host's measured tile width in `IIIF_IMAGE_TILE_HINTS` where it is
   set in production and restart web; after a size change, refresh the registered manifests of the documents
   concerned.
3. Close editing (site notice, maintenance slot): an editor tab opened before the rebase saves the old geometry
   back.
4. `annotation_frames rebase --service URL|--host HOSTNAME [--frames FILE] [--since <date the host changed>]`
   (dry run), then the same with `--apply --journal /srv/media/annotation-frames-rebase-YYYYMMDD.jsonl`. Take the
   date of the change itself: a date earlier than the change (the last good `verify`) lists as « drawn or moved
   since » zones that are still in the old frame.
5. Review each zone the rebase lists as « drawn or moved since » in the editor. One that sits right is in the new
   frame with an old stamp: `annotation_frames relabel --service URL --zone TILE:FEATURE …`. One that looks moved is
   in the old frame: `annotation_frames rebase --service URL|--host HOSTNAME --zone TILE:FEATURE …` (dry run, then
   `--apply --journal` with a new file).
6. `make -C deploy manage ARGS="es reindex_database"`; reopen editing.
7. A few days later, a dry `annotation_frames unstamp --journal <rebase journal>`: any « geometry reverted by a later
   save » is a zone an old editor tab saved back, now carrying the new stamp on old-frame geometry. For each such
   zone, run `annotation_frames unstamp --journal <rebase journal> --zone TILE:FEATURE --apply`, which puts the old
   stamp back on that zone alone (its other properties and its geometry stay), then
   `annotation_frames rebase --service URL --zone TILE:FEATURE --apply --journal <new journal>`, which moves it
   whatever its stamp source and without `--since`. A zone already restored is reported « already restored ».

Undo: `unstamp --journal PATH` (dry run, then `--apply`), newest journal first when several touched the same
zones, then reindex.

When to run `verify`: after the first `stamp` in production (with the refused-host browser check and `verify
--frames FILE --apply --journal PATH`, so the stock leaves `estimated`; when `verify --frames` then shows
`estimated` zones different from the measure, the estimate was wrong at stamp time: set the right
`IIIF_IMAGE_TILE_HINTS` entry and restart web, `unstamp --apply` the stamp journal, `stamp --apply` again with a new
journal, then `verify --frames FILE --apply --journal PATH`; zones saved after the stamp or edited since are not in
the stamp journal: `relabel` them (a dry `rebase` lists their ids); these zones were drawn on the real frame, never
`rebase` them), at each release rehearsal and Arches upgrade, after re-encoding the platform's own images (`verify
--host <own host>`), and once a year for refused hosts. Cantaloupe's minimum tile size is pinned in `compose.yaml`
to `IIIF_OWN_IMAGE_TILE`, so a Cantaloupe change does not move it silently.

Tell the editors: if the existing zones of an image look moved, stop drawing on that document and tell an
administrator.

## Auditing IIIF manifests and uploaded files

Deleting a manifest in the Image Service Manager or the admin removes only its `iiif_manifests` row: the `files`
rows and the files in `uploadedfiles/` stay, and Arches' own guard looks only at Arches annotations, comparing the
image service `@id` exactly (the bulk action in the admin skips it). Before deleting anything, run the audit: it
reads the database in one `REPEATABLE READ READ ONLY` transaction and writes nothing. Deletion stays manual, one
manifest at a time in the admin, after reading the report.

- **Run it with `--output-dir` under the media volume.** The web container's file system is not the host's, and
  `/srv/media/...` in the container is `MEDIA_HOST_DIR` on the host: write there, read the files on the host, and
  remove the directory when done:
  `make -C deploy manage ARGS="audit_iiif --output-dir /srv/media/audit-iiif-YYYYMMDD"`. Add `--checksums` to
  find files with the same content (sha256, computed only for files that share their size: slow on large TIFFs).
  `--report manifests|canvases|files|dangling|other_mentions` prints one CSV on standard output, for a local or
  development run only: in the image `make` prints « Entering directory » lines and the JSON logs go to the same
  output, so a redirect is not a clean CSV.
- **Columns** (UTF-8 with a byte order mark; `defusedcsv` neutralises a cell that opens a spreadsheet formula):
  - `manifests.csv`, one row per manifest: `id`, `globalid`, `label`, `kind` (`local` created here, `external`
    imported), `public_url`, `admin_url`, `canvases`, the tiles (provisional edits included) citing the manifest,
    one of its canvases or one of its images, `canvases_cited`, the `resources` (id, name, model) and `nodes` citing
    it, the `same_label_manifests`, `status`, `hint` and the latest `edit_log` mention (`last_edit_date`,
    `last_edit_type`). Only mentions of the manifest's uuid or of a canvas uuid are matched there: an empty value
    does not mean the manifest was never edited. `status` is `used` (a tile cites it, one of its canvases or one of
    its images), `unused`, or `empty` (no canvas and not cited). `hint` says `same images as #n`, `shares images
    with #n`, `only copy of these images` (deleting the row leaves those files with no manifest) or `no canvas`.
  - `canvases.csv`, one row per canvas of a local manifest: the manifest, `position`, `label`, `canvas_uuid`,
    `file_name`, the tiles citing the canvas and its image, `file_row_present` (found by canvas uuid or by file
    name), `file_on_disk` (`unknown` without a `files` row) and the other canvases on the same image
    (`manifest#position`). A canvas nothing cites is not unused: a manifest linked as a whole shows all its canvases
    in the viewer, and removing a canvas shifts the public `page-<n>` annotation URLs of the canvases after it.
  - `files.csv`, one row per `files` row: `fileid`, `path`, `size`, `tileid`, the `manifests` with a canvas on the
    image, `tiles_citing`, `on_disk` (`yes`, `no`, `unknown`) and `status`: `used` when a tile cites the file (by
    `file_id`, `/files/<id>` or its name), a canvas of a manifest uses it (by name or because its id is the canvas
    uuid) or it is attached to a tile, else `orphan`. A file missing on disk keeps its status; read `on_disk`.
    With `--checksums`: `sha256` and `same_content`.
  - `dangling.csv`: a reference stored in a tile to a manifest, canvas or local image (a relative path or one of
    our hosts) that does not exist (`kind`, `reference`, `host`, tiles, resources). A reference is local when it is
    relative, on one of this site's hosts, or when its path is `/manifest/<uuid>` or `/iiif/manifest/<uuid>` on any
    host (an old host of this site; the query is ignored); another host's `/<lang>/manifest/<uuid>` is an external
    manifest. An unregistered URL on the host of a registered external manifest adds « cited under another URL of
    its host? » to that manifest's `hint`. Any other absolute manifest URL
    that no `iiif_manifests` row carries is listed under kind `external-unregistered`: it is information, not
    counted in the self-check nor in the warning.
  - `other_mentions.csv`: mentions outside `tiles` that never make a manifest used, with their `kind` (`manifest`,
    `file id`, `image`, `url`): a `defaultManifest` in `cards.config` or `cards_x_nodes_x_widgets.config`,
    `workflow_history.componentdata` (the Biblissima cart), `load_staging.value`. `edit_log` is history only (the
    last-edit columns); the descriptors and Elasticsearch are derived and not read.
- **Read `dangling.csv` first.** Any row means a stored form of reference that the audit may not recognise: the
  command warns on the error output and the `unused` verdicts cannot be trusted until the rows are explained
  (production had none in November 2026; the count excludes `external-unregistered`).
- **Every approximation errs towards `used`.** The host of a local reference is ignored (legacy hosts, rewritten
  origins), uuids are compared without regard to case, an image is recognised by its file name after `/iiif/2/`,
  `/iiif/3/` or `uploadedfiles/` whatever the host, and an external manifest, canvas or image by its URL without
  scheme or trailing slash. An image shared by two manifests marks both used.
- **Use outside the database is not seen.** Requests from Biblissima or shared links appear only in the nginx
  access log on the host: before deleting an `unused` manifest, search it, for example
  `zgrep -h "/manifest/<globalid>" <NGINX_LOG_HOST_DIR>/*`; for a file, search its name too
  (`/iiifserver/iiif/[23]/<name>`). The log records paths percent-encoded (a space is `%20`): search the encoded
  name.

## Updating the application

A host never updates itself. An hourly watch finds the newest signed release its
channel allows, verifies it and mails the operators; an operator then installs
it, now or at a time chosen in advance, with one command. The release procedure
(tags, channels, the image chain) is in `RELEASES.md`; the alerts and what to do
about them are in [runbooks/release.md](runbooks/release.md).

### The « ready to install » mail

When the watch has verified a new release (signature, digest, revision), it
*arms* it and sends one mail to `ALERT_EMAILS`, subject
`[ManuSpectrum][Release] vX.Y.Z ready to install on <host>`, with
` (security fix)` appended when the signed tag carries `Security-Fix: yes`. The
body gives:

- the version, the channel, the image digest and the commit;
- the link of the GitHub release;
- the date to install by: 30 days after the oldest release still waiting, 14
  days for a security fix (`ReleasePendingTooLong` fires after it);
- a line when the release carries a security fix;
- « Re-run Ansible first » when the update would be refused until Ansible has
  run (below);
- the release notes (the body of the signed tag);
- the two commands, install now and choose a time.

Only one release is armed at a time: a newer verified tag replaces the armed one
and sends a new mail, unless an update is scheduled (below). The mail is sent
once per arming.

### Who can run it

The command is `/usr/local/sbin/manuspectrum-update`, root-owned, installed by
Ansible. It runs through `sudo` for the members of the group `manuspectrum-ops`,
who type their **own** password (never `NOPASSWD`). The members are the
inventory's `release_operators`: a subset of `admin_users`, never the service
account; by default every account of `admin_users`.

To remove an operator, take the account out of `release_operators` and run the
playbook again: the account leaves the group. An update already running is not
affected, and the playbook refuses to run while an update unit is active.

This restricts non-administrators only. A member of the `sudo` group (every
account of `admin_users`) keeps full `sudo` and can still run
`manuspectrum-update`; to withdraw an administrator, remove the account from
`admin_users` as well.

**Ansible and an update never run together.** While the `app` role runs, the
file `/run/manuspectrum/ansible-running` exists (root, removed at the end of the
run, failed or not; `/run` is emptied by a reboot). `--now`, `--at` and a
scheduled slot refuse while it exists (`Ansible is running on this host`; a
slot records `OUTCOME=refused REASON=busy`), and the playbook refuses to start
while an update unit is active. Right after a crash or a Ctrl-C of the Ansible controller
the file may be left behind (the next run replaces it, and it goes stale after 2 hours): when no run is active, remove it as root.

### Look before acting

```bash
ssh <account>@<host> sudo manuspectrum-update --status
```

prints the running release and its commit, the previous one, the armed release
(with its security and Ansible flags and whether the mail went out), how long
releases have been pending and their deadline, the held announcement (the
`held notice:` line: `none`, requested for a tag, or held since a time with the
time the announcement ends and whether the reminder went out), the schedule (if any, with its
outcome), an update in flight, the number of rollbacks, and a `ROLLBACK FAILED`
block when the last rollback did not work. It changes nothing.

### Install now

```bash
ssh -t <account>@<host> sudo manuspectrum-update --now [--hold-notice] vX.Y.Z
```

`--hold-notice` is for a release whose notes list data steps to run after the
install (« Keep the announcement up for the data steps »).

`-t` is required: the command needs a terminal. The tag must be the armed
release. It refuses at once when no release is armed, when the tag is not the
armed one, when a schedule exists (cancel it first) or when an update is
already running. Then it shows the release, its image and the warnings, asks you
to type `yes`, and starts the update as a systemd unit
(`manuspectrum-update@vX.Y.Z.service`) under the service account, following its
log on your screen. The site restarts and is unavailable while the new version
starts.

What the update does, in order:

1. **Checks, nothing changed yet.** It takes the update lock (waiting up to 15
   minutes for a running watch). The `.env` image and the checkout must be those
   of the running release, the worktree must be clean, no update may be in
   flight. It fetches the tags and checks that the tag still names the armed
   commit and the registry still holds the armed digest, that every key of the
   tag's `.env.example` is in `.env`, and that the files Ansible manages are the
   ones of that tag. It verifies the signature and revision of the armed
   image again. The same checks run before the confirmation, so a refusal
   costs nothing.
2. **Pre-update backup.** `make backup TAG=pre-update` from the running version
   (`BACKUP.md`). If the backup fails, nothing is changed.
3. **Switch.** It records the update as in flight, checks out the tag, rewrites
   the image in `.env`, recreates the running services whose configuration
   from the checkout changed after they started (nginx, Prometheus, Grafana…:
   a container keeps a mounted single file as it was when it started, and
   reads a mounted directory again only when it restarts; PostgreSQL too when
   `deploy/compose/postgres/init` changed, a restart that leaves its data as they
   are) and runs `make up`. A failed recreation fails the update, which rolls back.
4. **Readiness.** It polls `/readyz` inside the `web` container until it answers
   200, for at most `RELEASE_READY_WAIT_SECONDS` (600 s by default, counted from
   the start of the switch). The maximum is **1800 s** (inventory variable
   `env_release_ready_wait_seconds`, refused above it at the next Ansible run).
   A release whose migrations are long (a large table rewrite, a reindex) needs
   a larger value, set **before** the update: raise it in the inventory and run
   the playbook; a value set after the update started does not apply to it.
5. **Success:** the release becomes the running one (the former one becomes the
   previous one), the armed and pending records are cleared, and a mail
   `<tag> installed on <host>` is sent. The data steps of the release notes are
   never run by the update: it has no rollback once the migrations have run.
   Run them yourself, with the announcement held if the site is not in its
   final state until they end.
6. **Failure:** the previous commit and image are put back, the stack is started
   and `/readyz` awaited again (automatic rollback, below).

The data are never restored by an update, and `init` never runs.

Exit codes of `--now` (2 is a wrong command line):

| Code | Meaning |
| --- | --- |
| 0 | Installed, the application answers |
| 1 | Refused or not started, nothing was changed; the reason is the last `REASON=` line of `journalctl -u manuspectrum-update@<tag> -o cat` (`unarmed`, `drift`, `tag_moved`, `env_keys`, `managed_sources`, `verify`, `backup`, `lock`, `busy`, `fetch`) |
| 3 | Rolled back: the new version did not become ready, the previous one is back, the release stays armed |
| 4 | The rollback failed: the site may be down (see « After a failed rollback ») |
| 5 | The update unit was killed (a signal: reboot, out-of-memory, `systemctl kill`); the host may be half updated, see « After an interrupted update » |

A dropped SSH session, or Ctrl-C, stops only the on-screen follower: the update
is a systemd unit and keeps running. Follow it again with
`journalctl -fu manuspectrum-update@<tag> -o cat` and read the outcome with
`sudo manuspectrum-update --status`. The mails (installed, rolled back,
rollback failed) arrive either way.

### Schedule an update

```bash
ssh -t <account>@<host> sudo manuspectrum-update --at "YYYY-MM-DD HH:MM" [--window 30m] [--no-notice] [--hold-notice] vX.Y.Z
```

The time is Paris time. After the same checks as `--now` and a `yes`, the
command plans the site announcement, sets a systemd timer for that minute,
records the schedule and mails `<tag> scheduled for <slot> by <account>`. At the
slot the timer starts the same update as `--now`.

Rules, all checked before anything is set:

- the slot is 10 minutes to 30 days ahead;
- a time that does not exist or occurs twice because of the clock change (for
  example 02:30 on the last Sunday of March or October) is refused;
- the slot must not fall in the automatic reboot window of the host: from 60
  minutes before to 15 minutes after the reboot time of unattended upgrades,
  when it reboots automatically;
- 02:00 to 03:00 is accepted with a warning: the nightly backup runs then and the
  update waits for it. **23:00 is the recommended slot.**
- the host time zone must be `Europe/Paris` (the baseline role sets it): the
  reboot time and the backup timer are wall-clock times read as Paris time, and
  `--at` refuses on a host set to another zone (`timedatectl show -p Timezone`);
- `--window` (default `30m`, from 5 minutes to 4 hours) is how long after the
  slot the update may still start and how long the announcement lasts. **The
  window is enforced**: a slot that cannot start before its window ends is
  reported `missed` (reason `late`) and nothing is started, for example when the
  pre-update backup runs past the end of the window, or when the timer fires
  after it;
- only one schedule exists at a time; a schedule and a running update exclude
  each other, and `--now` is refused while a schedule exists.

**The announcement.** Unless `--no-notice` is given, the command creates a
« Maintenance » site announcement from the slot to the end of the window (text in
English and French: scheduled update of the site, brief interruption of service),
displayed like any announcement (`ACCEPTANCE.md` 4.4b). If it cannot be created,
nothing is scheduled. During the switch the application is down: nginx then
answers with the site's error page, which carries the announcement box. When the
update ends (installed or rolled back) the announcement ends at once; a refused
slot withdraws it; after a failed rollback it is extended by 24 hours.
`--hold-notice` changes only the case of a successful install (below).

**Keep the announcement up for the data steps.** A release can need commands
after the install while the site is not yet in its final state (1.1.0: `es
reindex_database --recalculate-descriptors`, which empties the database search
while it runs). Install it with `--hold-notice`, on `--now` or `--at`
(`--hold-notice` and `--no-notice` exclude each other):

- on success the announcement is not ended: it is extended once, to 24 hours
  after the install (`--status` shows when it ends). The watch only retries that
  extension if it failed; it never renews it, so an announcement left alone ends
  on its own and the record stays until `--end-notice`. The data steps are never
  run by the update. If they need longer, extend it by hand from the checkout:
  `make -C deploy site-notice ARGS="end <id> --at +24h"`;
- with `--now`, the command plans an announcement from the moment you confirm
  for 4 hours (the same text as a scheduled one; the install extends it); with
  `--at`, it is the one planned for the slot;
- a rollback, a failed rollback, a refusal, a missed slot, `--cancel` or an
  update that is interrupted after the switch began keep what they do today:
  the announcement ends, is extended 24 hours or is withdrawn, and nothing is
  held. A `--now` whose unit never started, was killed before the switch, or
  whose command was interrupted before the unit started also withdraws its
  announcement and holds nothing;
- `sudo manuspectrum-update --status` shows `held notice:` with the tag, the
  announcement id and since when;
- once the steps are done and checked, `sudo manuspectrum-update --end-notice`
  (terminal, no confirmation) ends the announcement at once, removes the record
  and mails `announcement of <tag> ended by <account>`. It runs under the update
  lock, so it answers « retry » while the watch or an update holds it, and it is
  refused while an update is running. An announcement deleted in the admin
  counts as ended: the record is removed and the command says so. With nothing
  held it says so. It does not look at the Ansible marker, and neither does the
  watch step;
- held for 4 hours (an internal default of the watch, like the publish grace),
  the watch mails `announcement of <tag> still held on <host>` once, with when
  the announcement ends, how to end it and how to extend it. It never ends the
  announcement itself and sends nothing when it lapses;
- one announcement is held at a time: `--hold-notice` is refused while one is
  held. A plain update is not blocked by a held announcement.

The state is `STATE_DIR/held-notice` (`TAG`, `NOTICE_ID`, `BY`; `SINCE`,
`UNTIL_EPOCH` and `NOTIFIED` once installed).

**Cancel.** `sudo manuspectrum-update --cancel` removes the timer slot and the
announcement and mails `schedule of <tag> cancelled`. It does not stop a running
update.

**A refused or missed slot.** At the slot the update repeats its checks. A slot
that fires after its window is `missed` with no check made, and an Ansible run
in progress at the slot makes it `refused` (`busy`). If one
fails (a dirty worktree, a moved tag, a failed backup, another update running) the schedule is kept with the outcome `refused` and the reason, the
announcement is withdrawn and a mail says why. If the host was off or busy and
the slot passed more than 15 minutes ago without a run, the next watch marks it
`missed` and mails. **A missed slot is never run late, and never at boot.** The
watch reports it at its next hourly run; do not expect the report at boot.
`--status` shows the outcome; acknowledge it with `sudo manuspectrum-update
--cancel` (this clears the alert `ReleaseScheduleFailed`), then schedule again or
install now.

**A newer release during a schedule.** The armed release is not replaced while
its schedule is open. The watch mails once that the newer tag is available and
holds it back; it is armed on the next hourly run after the scheduled update
ends or is cancelled.

### When the update refuses because Ansible must run first

Two things make the host refuse a tag until Ansible has run: a key that the
tag's `.env.example` expects and `.env` lacks (`env_keys`), and a file that
Ansible installs (the Ansible playbook and roles, the systemd and logrotate
templates, the update command, the release programs) that differs between the tag and the host
(`managed_sources`; the refusal lists the files). The mail already says
« Re-run Ansible first ». From a laptop checkout:

1. Check out the new tag (`git switch --detach vX.Y.Z`), with no uncommitted
   change in the managed paths (the playbook refuses otherwise). A clone that
   held a release before the package's line-ending fix needs
   `git submodule update --init --force` once: otherwise the CIDOC-CRM
   ontology of `pkg/` looks modified.
2. Run the playbook for the host (`deploy/ansible/README.md`).
3. Optionally, refresh the flag at once with
   `sudo systemctl start manuspectrum-watch.service`, then check that
   `sudo manuspectrum-update --status` shows `needs_ansible=0` on the armed
   release. Otherwise the flag stays at 1 until the next hourly watch run, which
   resets it silently (no new mail says the release is ready). The flag only
   informs: the update checks the host itself before installing.
4. Install again with `--now` or `--at`.

Ansible never changes the running version; it only brings the host's files up to
what the tag expects.

### After a rollback

The site runs the previous version and `--now` exits with 3 (or the rollback mail
`<tag> rolled back` arrives for a scheduled run). The release stays armed. Nothing
was restored: the database and the uploads are as the failed update left them.
`UpdateRolledBack` stays on for 64 hours. Read the cause
(`journalctl -u 'manuspectrum-update@*' -e`; usually a service that did not
become ready, a migration error or a full disk), fix it, and install again.

**A rollback does not undo database migrations.** It returns to the previous
image and commit, but the migrations the new version already applied stay
applied; the previous version then runs on a database that may be ahead of it.
That is why the update takes the `pre-update` backup first, and why a rolled-back
release should be understood before it is retried.

### After an interrupted update

`--now` exits with 5, or `--status` shows an `inflight` line with no update unit
running (a reboot or a kill in the middle of the switch). The update records its
progress in `inflight`, so no other update starts. Follow
[runbooks/release.md](runbooks/release.md) (« UpdateInterrupted » and
« UpdateRollbackFailed »): find out which version runs, repair or roll back by
hand, then run `sudo manuspectrum-update --resolved` as for a failed rollback.

### After a failed rollback

`--now` exits with 4, the mail subject says `ROLLBACK FAILED`, and `--status`
prints a `ROLLBACK FAILED` block. The site may be down. The update keeps the
in-flight record, so no other update starts until it is marked as resolved.

1. Repair the site from the checkout if the cause is plain (a service that
   needs a restart), or restore the `pre-update` backup (`make -C deploy restic
   ARGS="snapshots --tag pre-update"`, then `make -C deploy restore
   RESTIC_SNAPSHOT=<id> CONFIRM=yes ERASURES_CHECKED=yes`). **Restoring is a
   human decision**: read `BACKUP.md` (« Restore the stack », « Personal data »)
   first, it replaces the database and the uploads.
2. Check that the site answers (`make -C deploy status`, `/readyz`).
3. Run `sudo manuspectrum-update --resolved` (terminal, asks for `yes`): it removes
   the record, sets `ROLLBACK_FAILED` to 0, rewrites the metrics and mails who did
   it. It is refused while an update unit is active or an Ansible run holds its marker.
4. After a `--hold-notice` update that failed this way (or was killed after the
   switch), the announcement was extended by 24 hours and nothing is held: the mail
   names its id. Once the site is repaired, end it with
   `make -C deploy site-notice ARGS="end <id>"`.

Without it, `ROLLBACK_FAILED` returns to 0 only at the next successful update,
which cannot start while the record exists.

The mails of the watch and the update are sent to `ALERT_EMAILS` by the host's
own mail service; if the stack is down they still go out, because they do not
depend on it. Each alert of this procedure has a section in
[runbooks/release.md](runbooks/release.md).

## Draft register of processing

A draft for the CNRS data protection officer to complete and validate; the controller is the
CNRS (legal notice, `/<lang>/about/legal`).

| Processing | Data | Purpose | Retention |
| --- | --- | --- | --- |
| Accounts | User name, e-mail, name, password hash (Argon2), groups, two-factor secret (encrypted), acceptance of the terms with its version and date | Give access to describe and edit analyses | Until 24 months without sign-in (`ACCOUNT_RETENTION_MONTHS`), then anonymised after a notice 30 days before; never deleted. Superusers are never anonymised automatically |
| Login records | Sign-in successes and failures with the user name, address and time (django-axes tables) | Security, lockout | 6 months in the database (`LOGIN_RECORDS_RETENTION_DAYS`), then at most 6 months more in the monthly backups |
| Edit log | Who changed which resource and when (Arches `edit_log`) | Scientific traceability | With the data; the e-mail of a contributor is erased when the account is anonymised, the name stays as credit |
| Person resources | Names and affiliations of people in the scientific records | Attribution of data | With the data |
| Mails | Invitations and notices (embargo, workflow) to the people concerned; summaries to `ALERT_EMAILS` | Service notices, no unsubscribe link | Not stored by ManuSpectrum (the relay keeps its own logs) |
| Backups | The whole database, media and secrets, encrypted (restic) | Recovery | 7 daily, 4 weekly, 6 monthly (`BACKUP.md`) |
| Server logs | Access log without query string, error log, application log (sign-ins, failures, lockouts), container logs and system logs; the access, error and application logs and `auth.log` carry IP addresses | Operation | About one month on the host; one year in the hosting provider's TSM backup (`BACKUP.md` « Logs ») |

Rights are exercised at `CONTACT_EMAIL`. Erasures since a backup are replayed before reopening a
restored stack (`BACKUP.md`, "Personal data").
