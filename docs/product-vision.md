# Product vision: version 1

Status: agreed with the product owner on 21 December 2026, except the defaults listed at the end.

## In one sentence

An office worker who cannot code shows TeachOnce a task once in Chrome, and TeachOnce runs it for them from then on.

Version 1 is an MVP. It has to prove that this works, and works well, for one task: find invoice emails in Gmail, add them to an Excel online sheet, and email the user when it is done. There is no fixed deadline: finish it as well and as soon as we can.

## What the user does

1. **Record once.** The user does the task in Chrome while the extension records.
2. **Check what was captured.** The user sees the captured screens, drags over anything they do not want to send, and can describe the task in their own words. Nothing is sent before they agree.
3. **Answer a few questions.** The AI asks at most five, and only when the answer changes the result.
4. **Read the flow.** The user sees steps such as "Open Gmail", "Copy the invoice details" and "Add a row in Excel". n8n is not shown.
5. **Sign in** to the accounts the task needs.
6. **Try it, then switch it on.** The user sees a trial run and approves it once. After that, TeachOnce asks only when something unusual happens.
7. **Run it.** The user presses a button or sets a time, such as every day at 07:00. TeachOnce never guesses the start from the recording.
8. **Hear back.** The user gets an email when a run finishes and when it fails.
9. **Change it by asking.** The user writes, for example, "add a date column". There is no drag-and-drop editor.

## What TeachOnce provides

- Hosting: n8n runs on our server, and the user installs only the Chrome extension.
- Three supported apps: Gmail, Excel online and Google Sheets. For anything else, TeachOnce says it is not supported yet.
- A demo page where the user can try the flow and see it in plain steps.

## Not in version 1

- Showing n8n to the user. A button that opens it may come later.
- Drag-and-drop editing.
- Apps other than the three above, or anything outside Chrome.
- Full account security. Version 1 is for test accounts and a small group of testers.

## Who builds what

| Part of the journey | Front end and AI | Back end, data and test environment |
|---|---|---|
| Record | Extension | |
| Check and send | Screen to redact and describe the task | Store only the approved recording |
| Questions | AI writes them, dashboard shows them | Save questions and answers |
| Readable flow | AI writes plain step names, dashboard draws them | Serve the draft |
| Sign in | "Connect" buttons | Sign-in with Google and Microsoft, and storing the connection |
| Trial and switch on | Trial result and approval screen | Run the trial in n8n, then activate |
| Run | "Run now" button and time picker | Start and schedule runs |
| Hear back | | Emails for success and failure |
| Change by asking | AI edits the draft, dashboard shows the change | Save versions |

## What has to change in sprint 1

| Issue | Change |
|---|---|
| #2 Send recordings | The upload code stays. It must run after the user's check, not straight from "Done - Send". |
| #3 Record Gmail and Excel online | Correct the masking line. Today only typed text is masked. Text shown on a page, such as an email, is recorded. |
| #4 Review and confirm | Show plain steps, not n8n steps. Add the trial run and the approval to switch on. |
| #5 AI draft | Start by button or schedule instead of on each new email. Skip emails already handled, so repeat runs add no duplicates. |
| #6 Store recordings | No change. |
| #7 AI packet | Carry the user's task description and approval. |
| #8 Test n8n | No change for testing drafts offline. A hosted n8n that can reach Google and Microsoft is a separate issue. |
| #9 Draft and confirmation | Add AI questions and answers, "run now" and schedule. |

**New issues**

- Front end: check, redact and describe a recording before sending
- Front end: connect accounts
- AI: plain step names and at most five questions
- AI: change a workflow by message
- Back end: hosted n8n that can run a workflow for real
- Back end: sign-in with Google and Microsoft
- Back end: run now, schedule, and result emails

These do not all fit in sprint 1. Suggested order: check and redact, plain steps, one real run with a test account, then sign-in, schedule and editing by message.

## Risks to settle early

1. **Redacting a picture is not enough.** A recording also holds the page's text. Whatever the user covers has to be removed from that text too, before sending.
2. **n8n licence.** n8n's free licence limits running it as a hosted service where customers connect their own accounts, and a commercial agreement may be needed. This does not stop a private MVP on our own test accounts, but ask n8n before opening it to others.
3. **Google sign-in.** While our Google app is in "Testing" status, sign-ins are reported to expire after 7 days and testers are capped at 100. Check Google's current rules before inviting testers.
4. **Company Excel files.** Files on SharePoint, common in offices, are not supported yet.

## Decided for the trial run and the AI

- A trial run reads real email but writes to a test Excel file.
- The AI may see screenshots after the user has redacted them.

## Defaults we chose

The product owner has not decided these. We build them this way unless they object.

1. Password fields are always left out of the recording.
2. When the user covers part of a screen, the page text under it is removed as well.
3. "Unusual" means a missing value, an email that does not look like an invoice, or a sheet whose columns changed. TeachOnce then skips that item and asks the user.
