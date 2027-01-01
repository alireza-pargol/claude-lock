# Update and uninstall

## Update

```bash
claude-lock update            # git pull + ./install.sh (restarts the watchdog only while the proxy is live)
claude-lock update --check    # is there a newer release?
```

Updating needs the git folder from the [quick start](../start/quick-start.md). Installed from a ZIP? Unpack the new one over
the old folder and run the installer again.

The phone app checks for updates itself.

## Uninstall

To remove everything:

```bash
claude-lock off               # undo the lock
./install.sh --uninstall      # remove the app (settings stay in ~/.config/claude-lock); Windows: .\install.cmd -Uninstall
```

Uninstalling also takes the hooks of session control out of Claude Code's settings, and the token saver and the learning mod out of Claude Code if Claude Lock
installed them; a copy you installed yourself from GitHub is only switched off.
