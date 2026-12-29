# herdr-reminder

English | [简体中文](README.zh-CN.md)

Start several AI agents in [Herdr](https://github.com/herdrdev/herdr), do something else, and get **one** reminder when the batch is ready for you, not one per agent.

It fires when all three are true:

1. at least 2 agents have gone from working to done, or are blocked and waiting for you;
2. no agent is still working;
3. the last reminder was more than 10 minutes ago.

Then it plays a random sound, shows a Herdr notification with the task names, shakes the Herdr window and writes `runtime/alerts.json`. [herdr-phone-panel](https://github.com/sudo-ciallo-world/herdr-phone-panel) reads that file to push the reminder to a phone.

## Set up

Windows, Python 3 and a running Herdr. The paths are the ones from my PC, so change these first:

- `herdr_pipe.py`: `DEFAULT_SOCKET`, the path of your `herdr.sock`
- `reminder.pyw`: `SOUND_DIR`, a folder with your own sound files (none are included)
- `install.ps1`: `$python`, the path of your `pythonw.exe`

Then:

```powershell
python reminder.pyw --test   # fire one reminder now
.\install.ps1                # run at logon as administrator, no window
.\stop.ps1                   # stop it; add -Uninstall to remove the task
```

It asks Herdr for the agent states through its named pipe every 5 seconds. Herdr runs elevated on my PC, which is why the task does too: a normal process cannot open that pipe. The log is in `runtime/reminder.log`.
- Side-button cue: while the window shakes, the service broadcasts the `FocusFlowHerdrCue` window message and `mouse-next-pending\NextPending.ahk` draws a small card on the shaking window. A long press jumps to the next pending item and sets the `Local\HerdrReminderAck` event, which stops the shaking at once. After 3 minutes of being ignored while the user is present, the shake gets stronger.
