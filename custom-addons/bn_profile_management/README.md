# Profile Management (`bn_profile_management`)

Turns Odoo contacts (`res.partner`) into registered **Donor** and **Donee**
profiles. A donee can be welfare, microfinance, medical or student. Each
registered profile gets a unique registration ID, CNIC and mobile number
are validated, and the profile types can be configured without code.

**Depends on:** `bn_pos_customization`

## Main models

| Model | What it is |
| --- | --- |
| `res.partner` (extended) | Personal data (CNIC, father / spouse, DOB, gender, family members, documents ...), status and registration IDs |
| `res.partner.category` (extended) | A tag can be a **profile type**. Its list, form and search fields and its notebook pages are configurable, and it gets its own menu |
| `profile.management.page` | Catalogue of form pages (General, Donation, Welfare, Microfinance, Medical) |
| `res.partner.registration` | The unique ID a contact received for one tag (one per tag) |
| `profile.view.field` | One field of a Profile Type's list / search / form view, with its position |
| `area` | Area master (defined in `bn_master_setup`; Profile Management Managers can edit it) |
| `record.search` → `confirm.search` (wizards) | **Record Search**: find a profile before creating a new one |

Default tags created on install: Vendor, Donor, Donee, Individual,
Corporate / Institute, Welfare, Microfinance, Medical, Student, Employee,
Rider, Installer, Donation Box Rider, DB Donor.

## Process flow

```mermaid
flowchart TD
    A([Record Search<br/>Donor or Donee, by<br/>Registration ID / CNIC / Mobile]) --> B{Matches}
    B -->|one, any contact| F[Open that contact<br/>role / programme tag ADDED, existing tags kept]
    B -->|several| L[List of matches to pick from]
    B -->|none| N[New profile form<br/>pre-filled with the search values]
    N --> D[Draft]
    F --> D
    D -->|Register| V{Checks}
    V -->|fail| D
    V -->|pass| R[Registered<br/>one ID per tag with a pattern<br/>identity LOCKED]
    R -->|tag added later<br/>Record Search / donation| NT[Banner: tag without ID]
    NT -->|Register| V
    R -->|Change Request| CR[Change Request<br/>profile editable again]
    CR -->|Register| V
    CR -->|Print Info| D
    D -->|Reject| RJ[Rejected]
    CR -->|Reject| RJ
    RJ -->|Reset to Draft| D
```

### Checks on Register

- **Register** works from Draft or Change Request only. **Reject** works from
  Draft or Change Request; **Reset to Draft** from Rejected; **Change
  Request** from Registered. The status cannot be written directly.
- Individual donee: date of birth is required.
- Welfare / microfinance: the applicant must be at least 18 completed years
  old (age counts months and days).
- Donee: the CNIC must be valid for at least one more year.
- No other registered **Donee** with the same CNIC or mobile, and no other
  registered **Donor** with the same mobile. Only values that are filled in
  are compared, so two donees without a CNIC are not duplicates.
- If the same person is already registered as the other type (donor ↔
  donee), that registration ID is stored as the **Secondary Registration
  ID**.
- Welfare donees: needs `bn_welfare`, which creates the Welfare application
  and fills the Welfare form of the profile report (hooks
  `_profile_welfare_installed`, `action_welfare_application`,
  `_get_welfare`). Without it, registration stops with a clear message.
  Re-registering never creates a second Welfare application.

### Registered profiles are locked

Once **Registered**, a profile's identity (name, CNIC, mobile, date of
birth, address, photo, documents, registration IDs ...) cannot be changed
from any screen, import or API until a **Change Request** is made. Free-text
notes (*Details*, *Reference / Remarks*) and the branch stay editable.
**Adding** a tag is allowed, for example when a registered donee also
donates. **Removing** a tag needs a Change Request. Code running as superuser
is not blocked.

Consequence: HR copies an employee's email and mobile onto their contact.
If that contact is a registered profile, HR must raise a Change Request first.

### Mobile numbers

Every contact's mobile must be **exactly 10 digits** (e.g. `3001234567`).
Longer numbers such as `03001234567` or `+923001234567` are rejected; earlier
versions silently cut them to 10 characters instead.

### A donor needs a Mobile No. or a CNIC

A contact tagged **Donor** must have a **Mobile No. or a CNIC** (at least one),
for Individual and Corporate donors alike. It is checked whichever screen or
import saves the donor (back office, POS, offline POS orders, imports, API):

- when a donor is created,
- when its Mobile No. or CNIC is changed or cleared,
- when the Donor tag is added to a contact.

Addresses / child contacts of a company, archived contacts and contacts that
are not donors are not checked. Donors saved before this rule (17.0.1.9.9) that
have neither are kept: their other details can still be edited, the form shows
a note, and *Contacts > Filters > Donors without Mobile or CNIC* lists them.

### One contact per person

A person has **one** contact; each role (Donor, Donee, Welfare, Student ...)
is a **tag** on it. Saving a second contact for the same person is refused,
with a message naming the existing contact and its IDs:

- same **CNIC** as any other contact, or
- same **mobile + phone code** as another profile contact (a contact with a
  profile-type tag). Sharing a mobile with a vendor or employee is allowed.

**Record Search** looks at every contact, whatever its tags. When the person
exists, it **adds** the role / programme tag to that contact and opens it.

Contacts duplicated before this rule existed are not merged automatically.
Use *Contacts > select both > Action > Merge* to merge them.

### A unique ID per tag

Each tag can define its own ID format under *Master Setup > Profile
Management > Profile Types (Tags) > Unique Registration ID*:

| Token | Meaning |
| --- | --- |
| `{YY}` / `{YYYY}` | Registration year (26 / 2026) |
| `{BY}` | Birth year, 2 digits (needs the date of birth) |
| `{BY-}` | Birth year + `-`, for Individual contacts only |
| `{SEQ}` | Next number of the tag's own sequence, padded to *Number Length* |
| `{CHECK}` | Check digit, from the tag's *Check Digit Rule* |

Each pattern must contain `{SEQ}`. The form shows a live **Example**.
A sequence is created automatically for each tag.

Pre-configured on install / upgrade (only if empty, using the existing
sequences, so numbering and format continue unchanged):

| Tag | Pattern | Check digit | Example |
| --- | --- | --- | --- |
| Donee | `{YY}-{BY-}{SEQ}-{CHECK}` | 0/1 adult F/M, 4/5 minor F/M, 2/3 employee F/M | `26-90-00012-1` (organisation: `26-00012-1`) |
| Donor | `{YY}-{SEQ}-{CHECK}` | 6 individual, 7 organisation, 8 employee | `26-00012-6` |

**When IDs are created:** on **Register**, one ID for every tag of the
contact that has a pattern. The IDs appear on the profile's
**Registration IDs** tab. A tag added later to a registered contact (e.g. a
donor who now receives help) shows a banner and the **Register** button
again. If that role needs details the contact doesn't have yet, raise a
**Change Request**, complete them, then **Register**.

*Primary Registration ID* keeps the main ID (the Donee ID, otherwise the
Donor ID), so existing reports and integrations keep working. For a person
who is both, *Secondary Registration ID* is their Donor ID. IDs issued
before this version are recorded on the Registration IDs tab automatically
when the module is upgraded.

## Configuring a profile type

*Master Setup > Profile Management > Profile Types (Tags)*: tick **Enable in
Profile Management**, choose the **Form Pages**, then under **Fields and
their position** fill three lists. Add a field with *Add a line*, remove it
with the bin, and **drag the handle (⠿) to set its position**:

| Tab | What it drives | Position |
| --- | --- | --- |
| **List View** | The columns of the tag's list (then *State*) | Left to right |
| **Search View** | The fields offered when typing in the tag's search bar (images and computed fields such as Age cannot be searched and are skipped) | Order of the suggestions |
| **Form View** | The fields of the profile form's **General Information** page for contacts carrying the tag | Down the left column, then down the right column |

A menu and window action are created / updated for the tag automatically.
The views are **built from these lists** each time they are loaded:

- **List / search** follow the tag of the **menu** used (its action passes
  `profile_tag_view_ref`). Changes take effect on the next page load.
- **Form**: which fields show follows the **contact** - a contact with
  several profile tags shows everything any of them selects. Their
  **position** follows the tag of the menu the form was opened from; fields
  of the contact's other tags come after them. *Name*, *Tags*, *Mobile* and
  *Phone Code* are always shown. The header (name, photo, address, mobile,
  email, tags) keeps its place; fields the form had no place for (Phone, Job
  Position, Website, Tax ID ...) are laid out on the General Information page.
- The kanban view is the same for every tag.

Donor and Donee start with the columns, search fields and form fields their
screens showed before. (Technically the selections are also kept as
`profile_list_field_ids` / `profile_search_field_ids` /
`profile_form_field_ids`, synchronised with the ordered lists both ways.)

## Reports

Profile information sheet, microfinance application, user profile report
(Urdu font *Jameel Noori Nastaleeq* included).

## Security groups

| Group | Can |
| --- | --- |
| *Menu* | See the Profile Management app (implied by every group below) |
| *User* | Create, edit, register, reject and raise change requests on profiles |
| *Manager* | User + configure profile types and Areas (*Master Setup > Profile Management*; the group gives access to the Master Setup menu) |
| *Audit* | Read-only, including the configuration under Master Setup |
| *Administrator* | Everything, including delete |

## What changed in 17.0.1.2.0 - 17.0.1.6.0

| Problem in 17.0.1.1.0 | Fix |
| --- | --- |
| Users in the *Edit Donor* group could not log in (the rule hid their own contact) | Group and rule removed |
| Record Search on an existing person **replaced** all their tags and committed mid-request | Tags are added, nothing is committed early |
| Record Search for a Donor by mobile crashed (`phone_code_id`) | Fixed |
| Record Search with several matches crashed; with no donee type it did nothing | List of matches; clear messages |
| A registered profile could be completely rewritten (name, CNIC ...) | Locked until Change Request |
| Status could be changed in any order (reject a registered profile, register twice ...) | Status rules + Reject / Reset to Draft buttons |
| Donees without CNIC were blocked as duplicates of each other | Only filled-in values are compared |
| Age ignored month/day and was never refreshed (17-year-olds passed the 18+ check) | Exact, always current |
| Mobile numbers silently truncated to 10 characters | Rejected instead |
| Registering a Welfare donee crashed when the Welfare module is missing; re-registering created a second application | Clear message; one application |
| Hard-coded country id `177` in the Donor / Donee menus | `base.pk` |
| *Update Country Name* server action appended the phone code again on every run | Only once |
| The same person could exist as several contacts (one per role) | One contact per person; duplicates refused |
| Only Donor / Donee had an ID, in a hard-coded format | One ID per tag, pattern configured on the tag |
| Only 16 list / 10 search fields had a slot: choosing any other field on a tag silently did nothing | List, search and form built from the tag's settings |
| Configuration lived inside the Profile Management app | Moved to *Master Setup > Profile Management* (Profile Types, Area) |
| The position of fields was fixed | Set per tag by dragging, for list, search and form |

## Microfinance

The Microfinance application (scheme wizard, application form, the *Print
Microfinance Application* button and its opening after registering a
Microfinance donee) belongs to `bn_microfinance` since 17.0.1.7.0. Profile
Management works without it; the *Microfinance* tag and the *Microfinance
Details* page stay here.

## Known gaps

- Profiles can still be created (e.g. imported) directly in status
  Registered, without the registration checks.

## Tests

`tests/test_profile_management.py`, run with:

```bash
odoo-bin -d <db> -u bn_profile_management --test-enable --test-tags /bn_profile_management --stop-after-init
```
