# Walkthrough

A tour of Health Companion in the order the suggestions appear on the first screen. Every screenshot here is a capture of the running app talking to the real model. They are produced by [`web/e2e/screens.spec.ts`](../web/e2e/screens.spec.ts), and you can regenerate them with `npm --prefix web run e2e -- --project=screens`.

The wording of the agent's replies changes from run to run. The numbers do not: they come from the tools, which compute them from the same synthetic data every time.

Each step here has a sequence diagram of the events behind it in [flows](flows.md). If the protocol itself is new to you, start with [what AG-UI is, and why it helps](ag-ui.md).

## 1. The first screen

![The first screen: a chart and vitals on the left, six suggested questions in the middle, goals and an empty plan on the right, an empty protocol inspector along the bottom](screens/01-start.png)

Three columns and a dock:

- **Left: the data.** A main chart, and a list of six vitals with the last 30 days as a sparkline. Click a vital to put it on the chart. Use the arrow keys on the chart to read values day by day. These charts are drawn by the page from `/api/health`; the agent is not involved.
- **Middle: the conversation.** Each suggestion says which part of the protocol it shows.
- **Right: shared state.** Goals, the plan for next week, reminders. The agent and you both write to these.
- **Bottom: the protocol inspector.** Empty until the first message.

The notice "Synthetic data · Not medical advice" stays in the top bar on every screen.

## 2. An answer, a tool result, and the agent pointing the chart

Ask **"How did I sleep this week?"**

![The conversation shows a stacked chart of sleep stages for seven nights; the main chart on the left has the same seven days highlighted](screens/02-answer-with-chart.png)

Three things happen, and each is a different part of AG-UI:

1. **A tool call becomes a card.** The agent calls `get_sleep_nights`. The result arrives as `TOOL_CALL_RESULT`, and the page draws it as a chart of deep, REM, light and awake time. Open "arguments and result" on the card to see the raw JSON.
2. **The agent calls a tool that lives in the browser.** `focus_chart` is defined by the page and sent with every message. When the agent calls it, the page runs it: the main chart switches to sleep and highlights the week. The note under the chart says "shown by the agent".
3. **The text streams.** The reply arrives as many small `TEXT_MESSAGE_CONTENT` events. In the inspector they are folded into one row with a count.

Because of step 2, this one question took two runs. The inspector shows two `RunAgentInput` rows: the second carries the result of `focus_chart` back to the agent.

The agent usually asks for a summary of the week too (`summarize_metric`), which gets its own card. Some runs ask for the data and the highlight in the same step; the cards are the same, in a different order. [How it works](how-it-works.md#when-the-agent-asks-for-both-kinds-of-tool-in-one-step) explains what the server does in that case.

## 3. A full check, with live progress

Ask **"Is anything unusual this month?"**

![Part-way through: a Health check card lists Sleep and Heart as done while the top bar says Working; a notification already reports the first alerts](screens/03-check-in-progress.png)

The agent checks four areas one after another: sleep, heart, activity, blood pressure. While it works:

- The **Health check** card gains a row per area. It is not text from the model. It is an *activity*: the tool sends `ACTIVITY_SNAPSHOT` when the card first appears and `ACTIVITY_DELTA` (a JSON Patch) for each change.
- Each check is wrapped in `STEP_STARTED` and `STEP_FINISHED`.
- Each finding that needs a look arrives as a `CUSTOM` event named `health.alert`.

A note on honesty: each check is arithmetic over 90 rows and takes well under a millisecond. What you watch is the agent asking for the checks in turn. Nothing is slowed down to look busy.

![The check is complete: the reply lists the findings with their dates; the left column shows alert badges on Sleep and Resting heart rate; a notification reports five new alerts](screens/04-findings-and-alerts.png)

When the run ends you have:

- the agent's summary, most important first, with dates;
- one folded card per area. Open a card to see its findings, each with a **Show on chart** button;
- **Alerts** in the left column, and a badge on each vital an alert is about;
- one notification, which stays until you close it. Everything in it is also in the Alerts list.

The findings are the four patterns planted in the synthetic data: nine short nights (Nov 9 to 17), a raised resting heart rate over almost the same days (Nov 10 to 17), steps down for three weeks, and blood pressure running higher alongside ten missed doses. The tools find them from the daily values; they are not told where to look.

| The progress card | One check, opened | The notification |
| --- | --- | --- |
| ![The Health check card with four rows, each with a headline and a count to review](screens/04a-progress-card.png) | ![The Sleep check card, opened: Needs attention, 9 short nights in a row, Nov 9 – 17, and a Show on chart button](screens/04c-check-card-open.png) | ![A notification titled 5 new alerts, listing three and saying two more are under Alerts](screens/04b-alert-notification.png) |

The same findings are listed under **Alerts** in the left column:

![The top of the Alerts list: findings marked Needs attention, each with its dates, one sentence and a Show on chart button](screens/05a-alerts-list.png)

### In the inspector

![The protocol inspector with an ACTIVITY_DELTA event selected, showing its JSON Patch](screens/05-inspector-activity-delta.png)

Select any row to see its payload. Here an `ACTIVITY_DELTA` carries the patch that marks one area as done. The filter buttons at the top hide or show each family of events and count them.

Notice the order around each tool call: `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`, then the tool's own activity, step and custom events, then `TOOL_CALL_RESULT`.

## 4. A plan, through shared state

Ask **"Plan my next week around what you found."**

![The plan board on the right is filled with items grouped by day; the conversation shows a card saying how many items were written to the plan board](screens/06-plan-from-shared-state.png)

The agent calls `set_week_plan`, which writes the plan into shared state. The board on the right fills in from a `STATE_DELTA` event. The reply only says a plan was made; the items never appear in the conversation text.

Now edit the board. Tick an item, rename one, remove one, add your own:

| The board after an edit | The event that filled it |
| --- | --- |
| ![The plan board, with the first item ticked and a note that it was edited by you](screens/06a-plan-board.png) | ![The inspector with a STATE_DELTA selected: a JSON Patch that adds /plan](screens/06b-inspector-state-delta.png) |

The board now says "Edited by you". Your edit lives in the same state, and the page sends it with your next message. Ask "Which item on my plan have I done?" and the agent answers from what you changed.

The board is read-only while the agent is working, because the state it sends at the end of a run would overwrite an edit made in the middle.

## 5. Approval before a change

Ask **"Set my daily step goal to 9,000."**

![The conversation ends with an approval card asking to change the daily step goal from 8,000 to 9,000; the top bar says Waiting for you and the message box is disabled](screens/07-approval-request.png)

The agent does not change the goal. Its tool asks for confirmation, and the run ends with the outcome `interrupt`. The page turns the tool card into an approval card, the top bar says "Waiting for you", and the message box is disabled until you answer.

You can change the proposal before approving it:

![The approval card with the target changed to 8500 and the button reading Approve 8,500](screens/07a-approval-card.png)

Approve, and the page sends your answer in the `resume` field of the next run. The tool is called again with your answer, checks the number once more, and saves it:

![After approval: the card says the goal was updated from 8,000 to 8,500 and that you changed the number; the inspector shows the RunAgentInput that carried the answer](screens/08-approved-with-a-change.png)

![The goals card showing Steps 8,500 a day](screens/08a-goals.png)

Decline instead, and the card says nothing was changed.

"Remind me to take my pill at 8 in the morning" works the same way, with a title, a time and a repeat you can edit. Reminders are saved in the demo only; nothing is scheduled.

## 6. Context from the page

Click **Resting heart rate** in the vitals list, then ask **"What am I looking at on the chart right now?"**

The agent answers about resting heart rate, because the page sends what is on screen with every message, in the `context` field. Select the first `RunAgentInput` row in the inspector to see it.

## 7. Stop, and start over

While the agent is replying, **Send** becomes **Stop**. Stopping keeps what had arrived and marks the reply as stopped. You can carry on with a new message.

**New conversation** starts a fresh thread: the conversation, plan, reminders, alerts and inspector are cleared, and goals go back to their defaults.

## 8. Dark theme and narrow screens

![The same screen in the dark theme](screens/09-dark-theme.png)

The page follows your system's light or dark setting. The button at the top right switches to the other one; choosing the system's own setting again goes back to following it.

On a narrow screen the three columns become three sections, **Vitals**, **Chat** and **Plan**, shown one at a time:

| Chat | Vitals |
| --- | --- |
| ![The chat section on a narrow screen](screens/10-narrow-chat.png) | ![The vitals section on a narrow screen](screens/10a-narrow-vitals.png) |
