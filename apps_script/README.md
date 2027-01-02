# Drive folders for job applications

The **📁 CV + Cover Letter** button on each Telegram job card makes a folder in
your Google Drive with a tailored CV (PDF), an editable cover letter (Google
Doc) and the job description:

```
My Drive / Job Applications / <Company> - <Job title> (<date>) /
```

The files are written by a small Google Apps Script that runs as you. You set it
up once, in about 5 minutes.

## 1. Create the script

1. Open <https://script.google.com> with the Google account whose Drive you want
   to use, and click **New project**.
2. Name the project `Job Folders`.
3. Delete the sample code and paste the whole of `apps_script/JobFolders.gs`.
4. Click **Save**.

## 2. Set a secret token

1. Pick a long random string, for example from a password manager (at least 32
   characters). It works like a password between GitHub and your script.
2. In the script editor open **Project Settings** (the gear icon) → **Script
   Properties** → **Add script property**.
   - Property: `UPLOAD_TOKEN`
   - Value: your random string
3. Save.

## 3. Allow Drive access

1. Back in **Editor**, choose the function `authorize` in the toolbar and click
   **Run**.
2. Google asks for permission. Choose your account. You will see "Google hasn't
   verified this app" because the script is your own: click **Advanced** →
   **Go to Job Folders (unsafe)** → **Allow**.

## 4. Deploy as a web app

1. Click **Deploy** → **New deployment** → gear icon → **Web app**.
2. Set:
   - Execute as: **Me**
   - Who has access: **Anyone**. GitHub has no Google login, so the script
     checks the `UPLOAD_TOKEN` itself and ignores any request without it.
3. Click **Deploy**, then copy the **Web app URL** (it ends in `/exec`).
4. Optional check: open the URL in a browser. You should see
   `{"ok":true,"service":"job-folders"}`.

## 5. Add the GitHub secrets

In the GitHub repository: **Settings → Secrets and variables → Actions → New
repository secret**:

| Name | Value |
|---|---|
| `DRIVE_WEBAPP_URL` | the Web app URL from step 4 |
| `DRIVE_UPLOAD_TOKEN` | the same random string as `UPLOAD_TOKEN` |

That's it. Press **📁 CV + Cover Letter** on a job card. The bot replies with
the folder link after 2-4 minutes.

## Notes

- If you change the script later, use **Deploy → Manage deployments → Edit →
  New version**, so the URL stays the same.
- Pressing the button again for the same job on the same day replaces the files
  in that folder (old copies go to the Drive trash).
- The CV and letter use only facts from your master CV (`cv_master` table).
  Check the letter before you send it. It is a Google Doc, so you can edit it.
- Never put the token or the URL in the repository. The repo is public.

## Email drafts for LinkedIn posts (update, 2027-01)

The **✉️ Email** button on LinkedIn post cards (posts that show an email
address) asks this same script to create a **Gmail draft** to that address,
with your tailored CV attached. It only creates drafts and never sends
anything; you review and send the draft yourself from Gmail.

To turn it on, update the script once:

1. Open the `Job Folders` project at <https://script.google.com> and replace the
   code with the new `apps_script/JobFolders.gs`. Click **Save**.
2. Choose the function `authorize` and click **Run**. Google now also asks for
   Gmail permission: click **Advanced** → **Go to Job Folders (unsafe)** →
   **Allow**.
3. Click **Deploy** → **Manage deployments** → the pencil icon on your existing
   deployment → **Version: New version** → **Deploy**. Editing the existing
   deployment keeps the same Web app URL, so the GitHub secrets stay as they are.
4. Optional check: open the Web app URL. You should now see `"drafts":true`.
