# GraphSync for Windows x64

## Start the board

1. Extract the complete ZIP to a short writable local path such as `C:\GraphSync`. Keep the files together. Do not run the launcher inside the ZIP.
2. Close any other local GraphSync instance with **Stop GraphSync.cmd** in that instance's folder. The app uses loopback ports 3052 and 8052.
3. Double-click **Start GraphSync.cmd**. Your browser opens [Projects](http://127.0.0.1:3052/projects). The package includes Python, Node.js, the application dependencies and a production web build.
4. Choose **Register project** and enter the folder of an existing Git checkout. Choose **Create a dedicated local integration branch** to review and merge work from the board without moving the checked-out branch.
5. Open **Permissions → Check local tools**. Git for Windows is needed to register a repository. For autonomous work use Docker Desktop with a local Linux engine, BuildKit and a signed-in native Codex client accessible to the same Windows user. The launcher also checks the installed Codex desktop app. Initial public dependency downloads need internet access. You can inspect the board while a provider is unavailable.

## Run a task

Choose **Chat with Codex** and describe the change and expected result. Review the task and choose **Create and run**. You can also approve a plan, then schedule its tasks in **Codex workers**. Independent tasks can share a starting commit. Dependencies wait for local integration. The **Workforce** page shows session state. Resolve questions in **Decisions**. Use **Verification** for checks and screenshots. Inspect the proposed patch before committing it, then approve each verified merge separately.

Only enable a committed project skill after reviewing it. A changed skill needs a new review. The board shows delivered skills and routing information. The provider receives eligible files, approved context, selected skill text and task information under your account. Use repositories you are allowed to share.

**Stop GraphSync.cmd** requests a clean shutdown. Allow active work to finish. Reopen with **Start GraphSync.cmd** to recover eligible interrupted attempts. Keep the desktop server local to one trusted user. The API uses a fresh credential on launch. Never expose either port to a shared network.

## Data and updates

Each extracted folder has its own `.graphsync` data directory. An update does not automatically import a different installation's database. Stop the old copy and back up that directory before upgrading. Keep the old installation and backup until you have confirmed the new one works. Registered repository paths and the original Codex account must remain available for session recovery. Never run two installations against the same data.

The ZIP is an unsigned local build. The companion SHA-256 file identifies its bytes. `release.json` records the source revision, tool versions and web build. For supported project files, run limits and provider restrictions, see [README](../README.md). This package does not supply Git, Docker or Codex credentials.
