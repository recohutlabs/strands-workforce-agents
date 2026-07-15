# Slack setup for notebooks 02 and 03

The notebooks use Slack Socket Mode, so a public HTTP endpoint is not required.

## Create the app

1. Create a Slack app for the workspace where the reviewer will respond.
2. Enable **Socket Mode**.
3. Create an app-level token with `connections:write`; store it as `SLACK_APP_TOKEN`.
4. Under OAuth scopes, add the bot scopes `chat:write` and `im:write`.
5. Enable **Interactivity & Shortcuts**.
6. Install or reinstall the app in the workspace after changing scopes.
7. Store the bot token as `SLACK_BOT_TOKEN` and the reviewer member ID as
   `SLACK_APPROVER_USER_ID`.

```dotenv
SLACK_APP_TOKEN=xapp-...
SLACK_BOT_TOKEN=xoxb-...
SLACK_APPROVER_USER_ID=U...
```

Do not paste real values into a notebook cell or commit them.

## Interaction contract

- `allocation_approve` approves the exact displayed proposal.
- `allocation_reject` opens a modal; rejection feedback is required.
- Only `SLACK_APPROVER_USER_ID` may decide.
- Slack records the decision but never writes the task directly.
- A repeated click is safe because assignment execution is idempotent.

## Troubleshooting

- **App is no longer available:** verify that the app and both tokens belong to the same workspace,
  reinstall after scope changes, then restart the Socket Mode connection.
- **Buttons render but clicks do nothing:** confirm Socket Mode and Interactivity are enabled and the
  notebook connection cell is still active.
- **`not_authed` or `invalid_auth`:** rotate the affected token and update the local `.env` file.
- **Approval becomes stale:** inspect the task, workload, availability, or skill records that changed
  after review. Create a fresh proposal instead of forcing execution.

Official references: [Bolt for Python](https://docs.slack.dev/tools/bolt-python/creating-an-app/),
[Socket Mode](https://docs.slack.dev/tools/bolt-python/concepts/socket-mode/), and
[action handling](https://docs.slack.dev/tools/bolt-python/concepts/actions/).

