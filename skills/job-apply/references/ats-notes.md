# ATS Quirks, Selectors & Browser Fallback Reference

## 1. File uploads (never trigger the native OS file picker)

- Always call `page.locator("<file input>").set_input_files(RESUME)` on the hidden `<input type="file">`.
- Never click elements that open the Windows file picker ("Upload From Computer", `#methodButton--file`, "Attach", etc.).
- Register `page.on("filechooser", lambda fc: fc.set_files(RESUME))` as a safety net.

| ATS | File input / upload note |
|---|---|
| Greenhouse | `#resume` (input disappears after upload; verify filename text in page) |
| Ashby | `input#_systemfield_resume` (an autofill dropzone can appear before it; avoid `input[type=file].first`) |
| SmartRecruiters oneclick-ui | `input#spl-dropzone-file-input-1` (inside shadow `spl-dropzone`; `input#` qualifier required) |
| Rippling | first `input[type=file]` / `input[data-testid="input-resume"]`; upload FIRST, wait ~4-5s for parser, then reset names |
| HARMAN Avature | hidden `#resumeFile` via `set_input_files`; reveal `#methodButton--fileFieldSetContainer` (`display:block`), then click `#uploadFileResume` (Continue) to reach `ApplicationForm`. Never click `Upload From Computer` / `#methodButton--file`. |

## 2. Dynamic fields and parser garbage

- After dependent selects (e.g., phone country selection), re-extract/re-audit: IDs can change and new required fields can appear.
- Resume parsers (Rippling, HARMAN, Zoho) often split full names wrongly or invent bogus work/education rows. Always reset First name / Last name to `profile/answer-bank.json`.
- Re-extract after every navigation/Next/modal; shadow-DOM hosts can match instead of inner inputs.

## 3. ATS-specific quick reference

- **Greenhouse** (`job-boards.greenhouse.io/...`): click `Apply` to expand inline form. Fields: `#first_name`, `#last_name`, `#preferred_name`, `#email`, `#country` (react-select), `#phone`, `#candidate-location` (autocomplete), `#resume`, `#question_<id>` react-selects. 8-char email security codes go into `#security-input-0` ... `#security-input-7`. Stop before `Submit application`.
- **SmartRecruiters oneclick-ui** (`jobs.smartrecruiters.com/...`): click `I'm interested` / `#st-apply`. Shadow DOM selectors: `input#first-name-input`, `input#last-name-input`, `input#email-input`, `input#confirm-email-input`, `input#linkedin-input`, `input#spl-dropzone-file-input-1`. Avoid hardcoding `spl-form-element_N` IDs (they regenerate). Experience `Title*` (`spl-autocomplete`) clears on blur unless you click `spl-select-option`. `From*` month picker is a **flatpickr** inside `spl-date-field.shadowRoot` -> `spl-date-picker`; click previous-year arrow until target month/year appears. After `Next`, wait for `/screening` **and** `spl-radio` count > 0.
- **Pinpoint HQ** (`*.pinpointhq.com`): click `.react-select__placeholder` with `force=True`, type and click `.react-select__option`. Confirmation lands on `/applications/thanks?...`.
- **Comeet** (`www.comeet.co/jobs/.../apply?...`): often inside an `<iframe>` — extract the `src` and open directly. IDs: `#inputFirstName`, `#inputLastName`, `#inputEmail`, `#inputTel`, `#inputNote`, `input[type=file]#cv`. Do not tick optional `#gdprConsent`.
- **Phenom guest apply** (`careers.<company>.com/.../apply?jobSeqNo=...`): login-free guest wizard (`personalInformation` -> `workAndEducation` -> `jobSpecificQuestions` -> `applicationQuestionnaire` -> `applicationReview`). Wait for spinner overlays + `step=` URL change. On step 2, truncate parsed `experienceData[0].description` to <=1900 chars if validation fails and fill missing `educationData[i].degree`. Prefer `"Career Site"` / `"Company Website"` / `"Other"` over `"LinkedIn"` for `applicantSource`. Stop at anti-bot verification questions.
- **Zoho Recruit** (`*.zohorecruit.com` / `.in`): wait for resume-autofill spinner, reset names and malformed LinkedIn URL. Prefer `data-zcqa` selectors (`manual_First_Name`, `rec_City`, `manual_Current_Salary`, `manual_Expected_Salary`). At `data-zcqa="rec_$Captcha"`, make a best-effort CAPTCHA attempt (run `scripts/solve_captcha.py` if enabled, else vision/manual), then submit; only leave the tab open for the user if it cannot be solved.
- **Dynamic select / dropdown matching safety:** always prefer exact case-insensitive equality before substring matching — a substring check like `"man"` inside `"Woman"` selects the wrong option! For education/degree dropdowns, include punctuation-free variants (e.g., `BE/Btech`, `BTech`, `B.Tech`, `Bachelor`).
- **Aggregator URL resolution:** when a JS-heavy aggregator hides the outbound apply link (or `resolve_apply_url.py` returns `method=cdp_not_found`), search via `BRAVE_API_KEY` (auto-loaded from `.env`) or query public ATS board APIs (`api.ashbyhq.com/posting-api/job-board/<org>`, `boards-api.greenhouse.io/v1/boards/<org>/jobs`). Always verify the resolved posting's **company, location, and exact role title** match before applying, and skip Workday/SuccessFactors account-gated matches automatically.
- **Rippling** (`ats.rippling.com/...`): upload resume first; wait for parser; reset names; fill `#field-*` inputs and location combobox (`li[role=option]`). SMS consent `input[name=sms_opt_in][value=false]` is `aria-hidden="true"` — click it via JS (`el.click()`), not `check(force=True)`. **Never close the tab while the Apply button shows a loading spinner** — poll up to 25–30s for confirmation text/URL change before closing. Stop before `Apply` unless approved.
- **HARMAN Avature** (`jobsearch.harman.com/...`): fill normal fields, stop at required `Password*` / `Password Confirmation*` and registration privacy consent — never create an account or check that consent.
- **Mercor** (`careers-page.com/...`): redirects to WorkOS sign-in / biometric privacy consent -> record `blocked_auth` / `blocked_question`.
- **Lever** (`jobs.lever.co/.../apply`): straightforward form; hCaptcha on submit is handled by `submit_with_captcha` (optional self-hosted solver) or the agent's best-effort fallback; involve the user only if it cannot be solved.
- **LinkedIn Easy Apply** (when the user explicitly authorizes LinkedIn automation): click `Easy Apply`, fill the modal steps; inputs are addressable by their `aria-label` (e.g. `input[aria-label="How many years of work experience do you have with React.js?"]`); radio groups for commuting/onsite are often pre-selected; upload the tailored resume via the modal's `input[type=file]` and verify the filename on the Review step; click `Review`, verify all answers, then `Submit application`. Success text `Application submitted` appears on the job page. Call `page.bring_to_front()` before `page.screenshot()` on LinkedIn or the screenshot can time out waiting for fonts/animations.
- **Apple / Deloitte / other portals** requiring account sign-in: stop and hand off to the user.

Additional ATS covered by `scripts/harness/handlers.py`: **Dover**, **Workable**, **Eightfold**, **Breezy HR**, **Ashby**, **Recruiterflow**, **Trakstar**, **WP Job Openings / AWSM**, **Manatal**, and **GreytHR**.

### Workday / token multi-select inputs (skills, "Type to Add Skills")
- Workday step 2 (`#skills--skills`) and similar tag/token inputs **keep the previously typed term in the input after selecting an option**. If the next term is typed without clearing, the widget searches for concatenated text such as `MySQLAzure` and returns unrelated/empty options, silently dropping most skills.
- Always: (1) clear the input before every term (`fill("")` or Ctrl+A + Backspace), (2) type ONE term, (3) wait for `[data-automation-id=activeListContainer] [role=option]`, (4) click only an **exact normalized match** (never a `startswith`/substring fallback — it can select `Google Cloud Veo` for `Google Cloud`), (5) confirm the chip was added, then (6) clear the input again before the next term. Remove any malformed/wrong chips before continuing.
- Reusable helper in `scripts/harness/lib.py`:
  ```python
  from lib import add_multiselect_options
  added, skipped = add_multiselect_options(
      page, "#skills--skills", ["Python", "SQL", "React", "PostgreSQL"],
      option_selector="[data-automation-id=activeListContainer] [role=option]",
  )
  ```
  It clears before/after each term, requires an exact normalized match, returns only verified labels, and skips (never guesses) terms without an exact option.
- Workday also has **no bundled handler** in `handlers.py`; the applicant flow is a custom Playwright-over-CDP script (steps: My Information → My Experience → Application Questions → Voluntary Disclosures → Review → Submit).

## 4. Appendix A — Native `agent_browser` tool (inspection/debugging only)

- Call with an `args` array: `{ "args": ["open", "https://..."] }`.
- Explicit session: `{ "args": ["--session", "inspect", "open", "https://..."] }` (close with `["--session","inspect","close"]`).
- For `batch --bail`, put JSON array of command arrays in `stdin`.
- **Never pass `--json` in `args`** — the wrapper injects it.
- Set viewport first: `["set", "viewport", "1280", "800"]`. Avoid `screenshot --full`.
- `snapshot -i` returns `@eN` refs (stale after navigation/modal/re-render).
- Vision fallback: `["screenshot", "--annotate", "<workspace_root>/.artifacts/<name>.png"]`.
- **Do not use headless `agent_browser` for external ATS applications** (blocked by DataDome/Cloudflare).

## 5. Appendix B — Attaching native `agent_browser` to headed CDP 9222

```json
{ "args": ["--session", "debug", "--cdp", "9222", "--pin-tab", "set", "viewport", "1280", "800"] }
{ "args": ["--session", "debug", "--cdp", "9222", "--pin-tab", "open", "https://..."] }
{ "args": ["--session", "debug", "--cdp", "9222", "--pin-tab", "snapshot", "-i"] }
```

Close only your own tab with `curl -s http://127.0.0.1:9222/json/close/<targetId>`. Never close other tabs or the shared browser.
