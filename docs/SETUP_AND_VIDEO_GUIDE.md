# Set up your own copy and record your video

Each of us runs the project in our **own** AWS, Kaggle and Streamlit accounts and records our own video.
Everything happens in the browser, nothing to install on your laptop. Plan about 1.5 hours for setup.

You will end up with: the pipeline deployed in your AWS account, the app live on Streamlit Cloud, and a demo video.

**Code:** https://github.com/2025aa05012devvissuvamsi/bits-wilp-sem3-api-driven-grp-83-assignment-1

---

## 1. Accounts (use your BITS email)

**GitHub**
- Sign in (or sign up) at github.com.
- Open https://github.com/2025aa05012devvissuvamsi/bits-wilp-sem3-api-driven-grp-83-assignment-1 and click **Fork**
  (needed for Streamlit Cloud, which deploys from your own GitHub account).
  If the repo is private, ask the owner to add you as a collaborator first.

**Kaggle**
- Sign up at kaggle.com with your BITS email.
- Open https://www.kaggle.com/competitions/house-prices-advanced-regression-techniques → **Join Competition** → accept the rules.
  Without this the pipeline can't download the data.
- Profile picture → **Settings** → **API Tokens** → name it `grp83` → **Generate** → copy the token somewhere safe.

**AWS**
- Sign up at aws.amazon.com using **Continue with Google** and your BITS account.
- Set the region (top right) to **Asia Pacific (Sydney) ap-southeast-2**. Other regions are blocked for BITS accounts.
- Optional: Billing → Budgets → create a **$5 monthly** budget alert.

**Streamlit**
- Sign in at share.streamlit.io with **Continue with GitHub** (the account that has your fork).

---

## 2. Deploy the pipeline (AWS CloudShell, ~15 min)

1. AWS console (Sydney) → click the **`>_` CloudShell** icon in the top bar.
2. Run:
   ```bash
   git clone https://github.com/2025aa05012devvissuvamsi/bits-wilp-sem3-api-driven-grp-83-assignment-1.git grp83
   cd grp83
   sam build
   sam deploy --parameter-overrides KaggleApiToken=<your-kaggle-token>
   ```
   - `sam build` takes 5-10 min the first time, `sam deploy` another 5 min.
   - Private repo: when asked for a password, use a GitHub token (GitHub → Settings → Developer settings → Fine-grained tokens, read-only access to the repo).
3. At the end note the **Outputs**: `DataBucketName`, `DashboardUrl`, `AppPolicyArn`.

You do **not** upload any data. The first pipeline run downloads `train.csv` from Kaggle into S3 by itself.

---

## 3. Create the key the app will use (~5 min)

1. AWS console → **IAM** → Users → **Create user** → name `sem3-grp83-streamlit` → no console access → Next.
2. **Attach policies directly** → search for `AppUserPolicy` → tick the one starting with `grp83-housing-pipeline-AppUserPolicy` → Create user.
   (This policy was created by the deploy. It only allows access to this project.)
3. Open the user → **Security credentials** → **Create access key** → *Application running outside AWS* → download the .csv.

---

## 4. Put the app online (Streamlit Cloud, ~5 min)

1. share.streamlit.io → **Create app** → **Deploy a public app from GitHub**.
2. Repository: **your fork** (`<your-github-user>/bits-wilp-sem3-api-driven-grp-83-assignment-1`) · Branch: `main` ·
   Main file path: `app/app.py` · pick an App URL.
   To pick up later changes from the main repo: your fork on GitHub → **Sync fork** → **Update branch**.
3. **Advanced settings** → Python **3.13** → **Secrets**, paste with your keys from step 3:
   ```toml
   [aws]
   access_key_id = "AKIA..."
   secret_access_key = "..."
   region = "ap-southeast-2"

   [app]
   owner = "2025aa0xxxx"   # your BITS ID (or full BITS email), shows your name at the top
   group = "83"
   ```
4. **Deploy**, wait 2-4 min.
5. Settings → **Sharing** → *Only specific people can view* → add the lecturer and group emails (the app can start runs and reset data).

---

## 5. First run (smoke test)

1. Open your app. The tabs are empty and **Upload data** says the Kaggle data isn't in S3 yet.
2. Sidebar → **Run pipeline now**. Wait ~1-2 min for the green "finished successfully" message.
3. **History** shows the run with "Kaggle data downloaded", and Dashboard / Pre-processing / EDA have data.
   You're ready to record.

---

## 6. Record the video (10-12 min)

Screen recorder: OBS, Loom, Teams or Windows **Win + Alt + R** (Xbox Game Bar). Browser zoom 80-90%.

Before recording: turn **simulated batches off** in the sidebar, and keep the AWS console open in a second tab (Sydney).

| # | Show | Where | Covers |
|---|---|---|---|
| 1 | Business problem and dataset (30 s) | App → Dashboard (blue box) | 1.1, 1.2 |
| 2 | Architecture (1 min) | App → About | Overview |
| 3 | What got deployed (1 min) | AWS → CloudFormation → `grp83-housing-pipeline` → Resources; then Lambda, Step Functions | Deployment |
| 4 | Reset + manual run (2 min) | Sidebar → **Reset dataset** → **Run pipeline now**, watch the 4 steps turn green at the top | 1.5 |
| 5 | Pre-processing results (1 min) | App → Pre-processing tab (stats, missing values, imputation, types, scaling) | 1.3 |
| 6 | Add data and compare (2 min) | Upload data: download **500 rows, Market shift** → upload → **Upload and run now**, then EDA → Correlations → compare with the previous run | 1.2, 1.4 |
| 7 | EDA charts (1 min) | App → EDA (binning, encoding, feature importance, charts) | 1.4 |
| 8 | Every 2 minutes (2 min) | Upload another sample with **Upload** only → sidebar **Auto-run** on → open **History** and wait for the scheduled run to appear → auto-run off | 1.5 |
| 9 | Logs and cloud dashboard (1 min) | AWS → CloudWatch → Dashboards → `grp83-housing-pipeline`; app → AWS resources → CloudWatch; History tab | 1.5 |
| 10 | APIs (1-2 min) | App → APIs → Try it (one 200, one 404); Postman collection run | 3.1-3.3 |
| 11 | Wrap up (20 s) | | |

Upload the video to Google Drive → Share → **Anyone with the link can view** → test the link in a private window.

---

## 7. Postman screenshots (for the report)

1. App → **APIs** → **Use in Postman** → download the collection and the environment.
2. Postman (desktop or postman.com) → **Import** both.
3. Environment `grp83-aws` → paste `accessKey` / `secretKey` (the step 3 keys are fine) → save → select it.
4. Right-click the collection → **Run collection** → screenshot the results (13 × 200, plus 400/404 for the error cases).

---

## 8. After recording

- Make sure **auto-run is off** (sidebar toggle).
- After grading: CloudShell → `cd ~/grp83 && aws s3 rm s3://<DataBucketName> --recursive && sam delete`.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| "explicit deny in a service control policy" | Wrong region. Switch the console to Sydney (ap-southeast-2) |
| First run fails at GenerateBatch with a Kaggle error | Accept the competition rules on Kaggle, then redeploy with the right `KaggleApiToken` |
| "raw/train.csv is missing and no Kaggle token is set" | You deployed without `--parameter-overrides KaggleApiToken=...`, redeploy with it |
| App shows "Could not reach AWS" | Check the Streamlit secrets (keys, region) and that `AppUserPolicy` is attached to the user |
| App error after pushing code changes | Streamlit → Manage app → ⋮ → **Reboot app** |
| CloudShell disconnected | Reopen it, your `~/grp83` folder is still there |
