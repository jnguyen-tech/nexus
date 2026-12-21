# Start the Nexus hub automatically

The hub (`gipsy_hub`, the "brain") is the program on your PC that every Nexus app talks to. Until now you had to double-click `start_hub.bat` and keep its black window open. Now there are two ways it starts by itself, and they work together.

| What | When the hub starts | Covers |
|---|---|---|
| **Auto-start at login** (`autostart_on.bat`) | Every time you log in to Windows | Everything: Windows app, iPhone, iPad, web app, laptop |
| **The Windows app wakes it up** (built in) | When you open the Windows app on the PC and it can't reach the hub | Only the Windows app on the PC itself |

**Why both?** The phone, iPad, laptop and web app reach the hub over Wi-Fi or Tailscale. They can't start a program on your PC, so the hub has to be running already. Auto-start at login makes sure it is. The Windows app's wake-up is the backup, for example after you ran `stop_hub.bat` or game mode closed things down.

**Does it cost anything while I game?** Almost nothing. The hub itself is a small Python web server. The big part is the AI models in Ollama, and the hub already unloads them from the graphics card after 10 minutes idle (and right away in game mode). So a hub sitting in the background uses a little RAM and no GPU.

**Can two hubs end up running?** No. Before it starts, the hub checks whether something already answers on port 8765. If one does, the new copy prints "already running" and quits. So login auto-start, the app and `start_hub.bat` can all fire without clashing.

## Turn it on (one time, about 1 minute)

1. **Get the new files.** Open **GitHub Desktop**, pick the `nexus` repo, click **Fetch origin**, then **Pull origin**. (This updates `D:\Nexus\nexus` with these changes.)
2. **Close the old hub window** if one is open (the black "Gipsy Hub" window). Otherwise the hub keeps running the old code.
3. Open `D:\Nexus\nexus\gipsy_hub` and double-click **`autostart_on.bat`**.
   - *What it does:* puts a shortcut named **Nexus Hub** in your Windows **Startup folder**. Windows runs everything in that folder when you log in. The shortcut runs `start_hub_hidden.vbs`, which starts the hub with **no window** (using `pythonw.exe`, the "no console" version of Python).
   - It also starts the hub right now, hidden, so you don't have to log out to try it.
   - No admin password needed, because the Startup folder is your own.
4. **Check it works.** Wait about 10 seconds, then open <http://127.0.0.1:8765/api/health> in a browser. You should see text starting with `{"name":"Gipsy Hub"`. Or just open the Nexus app: the status line should say **Online**.
5. **Get the new Windows app** (for the wake-up backup): on GitHub, go to **Actions > Build Nexus apps**, open the newest run, download **nexus-windows**, and unzip it over `D:\Nexus\app`.

That's it. From the next login on, the hub is just there.

## Where things are now

- **The hub's messages** (what the black window used to show) go to `gipsy_hub\hub.log`. Open it with Notepad if something seems wrong. When it passes 5 MB it's renamed to `hub.old.log` and a fresh one starts.
- **See that it's set to start:** Task Manager > **Startup apps** lists **Nexus Hub** (or `wscript.exe`). You can switch it off there too.
- **Where the app looks for the hub:** every time the hub starts it writes its folder into `%LOCALAPPDATA%\Nexus\hub-folder.txt`. The Windows app reads that file to know which `start_hub_hidden.vbs` to run. If the file isn't there yet, it tries `D:\Nexus\nexus\gipsy_hub`.

## The other files

| File | What it does |
|---|---|
| `autostart_on.bat` | Start the hub hidden at every login (and right now) |
| `autostart_off.bat` | Stop starting it at login. A hub that's already running keeps running until you log out |
| `stop_hub.bat` | Stop the hub now, even the hidden one. It finds the program using port 8765 and closes it |
| `start_hub.bat` | The old way, with a window. Handy when you want to watch the hub's messages live |
| `start_hub_hidden.vbs` | Starts the hub with no window. The two auto-starts both use it |

## Troubleshooting

- **App still says "Can't reach your PC".** Open <http://127.0.0.1:8765/api/health>. If that works, the hub is fine and the app's address is wrong: in the app's Settings, set Home Wi-Fi to `http://127.0.0.1:8765` on the PC. If it doesn't open, read the end of `hub.log`.
- **A popup says "The Nexus hub isn't installed in this folder yet".** The `.venv` folder is missing. Double-click `install_hub.bat` once, then try again.
- **You changed the hub's code or `config.json`.** Run `stop_hub.bat`, then open the app (or double-click `start_hub_hidden.vbs`) so it starts again with the changes.
- **Phone says it can't reach the PC.** The PC must be on (not asleep or shut down) and Tailscale must be running on it. The hub can only start once Windows is logged in.
