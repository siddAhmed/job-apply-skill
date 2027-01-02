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
- **Aggregator URL resolution:** when a JS-heavy aggregator hides the outbound apply link (or `resolve_apply_url.py` returns `method=cdp_not_found`), search via `BRAVE_API_KEY` (auto-loaded from `.env`) or query public ATS board APIs (`api.ashbyhq.com/posting-api/job-board/<org>`, `boards-api.greenhouse.io/v1/boards/<org>/jobs`). Always verify the resolved posting's **company, location, and exact role title** match before applying, and retain eligible roles and park any required login or account step for the user.
- **Rippling** (`ats.rippling.com/...`): upload resume first; wait for parser; reset names; fill `#field-*` inputs and location combobox (`li[role=option]`). SMS consent `input[name=sms_opt_in][value=false]` is `aria-hidden="true"` — click it via JS (`el.click()`), not `check(force=True)`. **Never close the tab while the Apply button shows a loading spinner** — poll up to 25–30s for confirmation text/URL change before closing. Stop before `Apply` unless approved.
- **HARMAN Avature** (`jobsearch.harman.com/...`): fill normal fields, stop at required `Password*` / `Password Confirmation*` and registration privacy consent — never create an account or check that consent.
- **Naukri** (`www.naukri.com/job-listings-*`, bundled handler `naukri`): captures `/jobapi/v4/job/<id>` on load to detect `loggedIn`, `jobId`, and reCAPTCHA `406`; stops on reCAPTCHA, login, expired, already-applied, or `#company-site-button` external redirects. **Dry-run (`submit=False`) never clicks `#apply-button`** because one-click postings submit immediately with the saved profile resume (no per-job PDF upload). In submit mode, clicks `#apply-button:visible` once, handles the `.chatbot_DrawerContentWrapper` drawer (JS `.click()` for offscreen `input.ssrc__radio`, `keyboard.type()` for `div[id^=userInput__]`, then `.sendMsg`), and verifies `multiApplyResp[<jobId>] == 200` (not just aggregate page text).
- **Indeed** (`*.indeed.com/viewjob?jk=...` and `smartapply.indeed.com/...`, bundled handler `indeed`): rejects cookies, detects Cloudflare (`Just a moment...` / `Humans only` / Turnstile), visible reCAPTCHA challenge iframes (ignoring hidden invisible reCAPTCHA Enterprise textareas), sign-in walls, expired jobs, and external `Apply on company site` links. Navigates into `[data-testid="viewjob-indeed-apply"]` -> SmartApply wizard (`/profile-location`, `/resume-selection`, `/questions-module`, `/review-module`), waits for `"Preparing review"` to finish and `button[data-testid="submit-application-button"]` to render, keeps the saved resume card intact during dry-runs so it doesn't overwrite the profile resume, leaves job-alert checkboxes unchecked, and never fabricates durations for skill/domain-specific years questions.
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

## 6. Apply gates & platform notes (verified 2026-12-31 evening)

Use these as fast pre-flight checks before spending time filling a form. For every gate: leave the tab open, save a screenshot, record `blocked_question` with the exact URL and gate text, and move on.

| Platform / pattern | Detection / exact gate text | Action / notes |
|---|---|---|
| Naukri reCAPTCHA | `To continue your request please check the box to let us know you're human`; Google reCAPTCHA iframe; API `jobapi/v4/job/<id>` returns `{"message":"recaptcha required","statusCode":406}` | Park all affected Naukri jobs as `blocked_question`. Do not solve or bypass; do not open many Naukri tabs concurrently. Cooldown may clear it. |
| Oracle Cloud HCM guest apply | `/apply/email` says `You don't need to have an account`; after email + NEXT, `Confirm Your Identity` shows `#pin-code-1`..`#pin-code-6` and says a verification code was sent | Park unless the user supplies the code or explicitly authorises Gmail OTP retrieval. Buttons: `ACCEPT COOKIES`/`REJECT COOKIES`; guest email `#primary-email-0`; honeypot `#honey-pot-0`/`#honey-pot-1`. |
| Taleo enterprise | Session-prefixed ids (`et-ef-content-ftf-gp-...`), `Applying for: <role> (Job Number: N)` in page text | Use suffix selectors; dependent Country -> State -> City selects need waits; clean parser garbage; `input[id$="esignature_FullName"]` (lowercase `e`); hidden-but-required selects need JS `change`; ignore hidden password-reconfirm alert; skip optional post-submit account creation. Identify the right tab by job number. |
| Workday create-account gate | `/apply/applyManually` or `autofillWithResume` -> `Create Account` with `data-automation-id=createAccountSubmitButton`, `verifyPassword`, `signInLink`, `Password*`, `Verify New Password*` | Park as `blocked_question`; no guest option. If the Workday URL says `The page you are looking for doesn't exist.` and search API total is 0, check the employer's current ATS (e.g. Avature). |
| SuccessFactors | `career*.successfactors.eu/careers?company=...`, `Career Opportunities: Sign In`, `Already have an account?`, `Not a registered user yet? Create an account to apply` | No guest apply — park. `/talentcommunity/apply/<id>` often redirects here. |
| Avature careersmarketplace | `ApplicationMethods?jobId=...` -> `Register?jobId=...` (`Register, step 2 of 4`) with `Create a password *` / `Please type your password again *` | Park as `blocked_question`; no account creation. Parser may split name into First / Last and create malformed work/education rows. |
| Darwinbox candidate portal | `*.darwinbox.in/ms/candidatev2/main/auth/login` shows Sign In / Sign Up + email/password and Cloudflare Turnstile | Park as `blocked_question` with the sign-in URL. |
| Glassdoor listing | `Sign in to apply` (often two buttons); no guest apply | Park with listing URL. If the employer site is only `mailto:`, report the blocker rather than trying aggregator flows. Do not attempt Cloudflare "Humans only" checks. |
| LinkedIn without Easy Apply | `Not currently accepting applications`, `Responses managed off LinkedIn`, plain-text `Apply directly` with no `href` | Resolve the employer ATS by searching exact JD/title; verify company/location/role; apply there. Otherwise park. |
| Workable | Apply control may be `<a data-ui="apply-button">Apply for this job</a>`; `/apply/` has optional Photo + Resume file inputs | `h_workable` now matches the anchor and falls back to `job_url + /apply/`. Attach to the Resume input (often `input[type=file]` index 1), verify `input.files[0].name`; visible filename may contain a visual space. |
| BreezyHR | Work-history rows created from projects; hidden `input[name=ccpaAgreement]`/custom consent checkbox; dynamic `section_<qid>_question_0` steps after Continue | Delete bogus rows via `form li.experience a.del-pos`; `input[type=date].fill('YYYY-MM-DD')`; click hidden consent via `evaluate("e => e.click()")` and verify checked. `h_breezy` now ticks hidden privacy/CCPA consent checkboxes. Re-extract after each Continue. |
| Confirmation lag (Workday-backed career sites) | Submit succeeds but posting-specific receipt appears a few seconds later | Recheck the post-submit URL/body before logging `blocked_question`; never retry submit blindly; match requisition/job number in the receipt. |

## 7. CaptchaKraken usage (only when the user explicitly authorizes solving)

- **Local server check:** `curl --noproxy "*" -s -m 3 http://127.0.0.1:8000/health` should return `200` with `{}`. The local model config lives in `~/.captchakraken/selfhost.json` (do not print `key`).
- **Vendor widgets (reCAPTCHA, Turnstile, hCaptcha, etc.):** use `scripts/solve_captcha.py --root . --cdp http://127.0.0.1:9222 --client-python "<python with captchakraken>" --no-start --url-contains "<unique tab URL substring>" --timeout 240 --json`. Do not touch the tab while it solves. A successful Naukri reCAPTCHA solve reports verdicts `new-challenge` then `accepted`.
- **Plain image CAPTCHAs:** if the page-level attach reports `NoCaptchaFoundError`, screenshot the current captcha element and run the image CLI (`captchakraken.exe <image.png>`) with `VLLM_BASE_URL`, `CAPTCHA_KRAKEN_API_KEY` loaded from `~/.captchakraken/selfhost.json`, and `CAPTCHA_KRAKEN_AUTOSTART=0`. Use `actions[].text`; keep `fallbacks[]` in mind. Re-screenshot after every failed attempt because the image refreshes.
- **Keka:** success text is on the SPA before the URL changes to `/careers/success/<id>`; confirm both. Clear duplicated `#middleName` and verify current-job/relieving-date fields before submitting.
- **Naukri:** after solving the reCAPTCHA, click `#apply-button` exactly once. Some postings submit immediately; others open the chatbot (answer from `profile/answer-bank.json`, use `No experience` for undocumented technologies, and skip optional questions that are not documented). Verify `multiApplyResp[<jobId>] == 200` and `Applied to "<role>"`.

## 8. Oracle Cloud HCM full guest form (verified 2027-01-01)

- **OTP gate:** `/apply/email` -> `Confirm Your Identity` with `#pin-code-1`..`#pin-code-6`. Only use Gmail OTP when the user explicitly authorizes it. Verify sender/subject/time; never store the OTP.
- **Form ids:** suffix-based (`lastName-*`, `firstName-*`, `middleNames-*`, `knownAs-*`, `country-*`, `addressLine1-*`, `city-*`, `postalCode-*`, `region2-*`, `fullName-*`). The State field is a combobox whose listbox is `#region2-*-listbox`; click the exact option text.
- **Uploads:** `attachment-upload-*` inputs exist for both Resume and Cover Letter. Scope by nearby label text; verify the UI shows the tailored resume filename + `REMOVE RESUME`. Remove/replace stale prefilled resumes.
- **Buttons vs hidden radios:** question groups use `.cx-select-pills-container` buttons with `aria-checked`; some required questions are hidden radio inputs that only show as `.input-row--invalid` after the first SUBMIT click. Answer them from `profile/answer-bank.json` and resubmit once.
- **Work/education dialogs:** `button.save-btn` saves each entry. Degree is required in the education dialog. Calendar fields are comboboxes with `#<id>-listbox` options.
- **Optional sections:** Languages and Licenses can be skipped when proficiency/licence facts are not documented; never guess. Marketing communications opt-in stays unchecked.
- **Confirmation:** My Applications page (`/sites/<site>/my-profile`) with exact role, location, requisition id, status and `Applied on` date.

### Generic gate-detection checklist before submit
1. Read the full page text and title; check for `Sign In`, `Create Account`, `Register`, `Verify New Password`, `Confirm Your Identity`, `verification code`, `captcha`/`reCAPTCHA`/`Turnstile`, `check the box to let us know you're human`.
2. If any gate is present and the user did not supply a credential/code or authorise solving, stop and record `blocked_question`.
3. If the page is a multi-step wizard, confirm the current step and exact requisition/job number before filling anything.
4. Before submit, verify resume attachment, all required fields, notice period (quoted 30 days), salary units, and multi-skill year questions; then submit once and wait for a posting-specific confirmation.
