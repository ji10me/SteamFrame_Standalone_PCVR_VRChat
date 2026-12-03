# Setup from a Linux PC

[日本語](LINUX_INSTALL.md) / [English README](../README.en.md) / [Windows setup (Japanese)](EASY_INSTALLER.md)

This does the same installation as `FrameSetup.exe`, but by hand from a Linux PC over SSH. It runs the same package and the same `frame_setup.py` that the EXE carries, as the Frame's normal user.

**Status:** alpha. `check`, `install`, `uninstall` and retrying after a failed install were run from a Linux PC on a real Frame that had no VRChat, Proton Experimental or Proton EasyAntiCheat Runtime installed. Removing the Android version and the optional swap have not been tried yet.

Each step is marked **[required]** or **[optional]**. Optional steps are integrity checks or a preflight look; you can skip them and still install, but they are recommended.

## What you need

- **SSH access to the Frame** as `steamos`, without a password prompt. Setting up SSH is not covered here. The installer refuses to run as root.
- **On the Frame**
  - You are signed in to your own Steam account and Steam is running.
  - Developer Mode is on (Settings → System → Developer Mode). The installer needs it to read and write Steam settings.
  - VRChat is completely closed.
  - At least 12 GiB free: the installer's preflight check asks for that much. Starting from nothing, an install actually used about 4.5 GiB (VRChat 1.2 GiB, Proton Experimental 1.5 GiB, the dedicated runtime 1.5 GiB, Steam's compatibility data 0.4 GiB). VRChat's cache grows with use. With the optional swap, 40 GiB or more is recommended.
  - It is connected to the internet.
- **On the PC:** `ssh`, `unzip`, `7z` (7-Zip), and `sha256sum` for the optional check.
- You accept Steam's agreements and sign in to Steam and VRChat yourself. If a prompt appears on the Frame, answer it there.

Run everything below in the same shell. First set the target and check the connection:

```sh
FRAME=steamos@<Frame host name or IP>
BASE=.local/share/frame-pcvr-easy
ssh "$FRAME" true && echo "SSH OK"
```

## 1. Download [required]

From the top (newest) release on the [Releases](https://github.com/ji10me/SteamFrame_Standalone_PCVR_VRChat/releases) page, download `SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip` into a `frame-setup` folder, with your browser or by copying the link and running `curl -fLO <link>`.

```sh
mkdir -p frame-setup && cd frame-setup
# put SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip here
```

**[optional] Check the ZIP:** compare the printed value by eye with the `sha256:` shown next to the file on the release page. If they differ, stop.

```sh
sha256sum SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip
```

Unzip it. `setup/LICENSE.txt` contains the license and the no-warranty notice; read it before installing.

```sh
unzip -o SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip -d setup
```

## 2. Extract the install package [required]

What you send to the Frame is the ZIP (the "payload") stored as a resource inside `FrameSetup.exe`. Extract it with `7z`:

```sh
7z e -tPE -so setup/FrameSetup.exe .rsrc/RCDATA/101 > frame-payload.zip
```

The payload is part of the EXE, so checking the ZIP in step 1 covers it too.

## 3. Send it to the Frame and unpack it [required]

This creates a folder only you can read (mode 0700), sends the payload there and unpacks it.

```sh
ssh "$FRAME" "umask 077; mkdir -p $BASE/staging && cat > $BASE/staging/frame-payload.zip" < frame-payload.zip
ssh "$FRAME" "umask 077; cd $BASE/staging && mkdir kit && unzip -q frame-payload.zip -d kit && rm frame-payload.zip"
```

If `mkdir kit` fails with "File exists", an earlier unpack is still there. Run the cleanup in step 6, then try again.

## 4. Preflight check [optional]

Read-only; it changes nothing.

```sh
ssh "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py check"
```

It prints one line of JSON. `"ready": true` means you can install. If `false`, `"errors"` lists the reasons, in Japanese (the exit status is 0 either way).

- "VRChatを完全に終了してから…": quit VRChat.
- "Steamを起動し、開発者モードを有効にしてください": see "What you need".
- "Steamで先にインストールしてください: VRChat", "…の導入を確認できません" or "…の構成を確認できません": `install` fetches the missing components and PCVR VRChat from Steam, so these are fine at this point.
- A Proton version difference under `"warnings"` does not stop the install.

## 5. Install [required]

If you have read `setup/LICENSE.txt` and agree, run this with `--accept-alpha-license`. It means the same as the checkbox in the EXE.

```sh
ssh -o ServerAliveInterval=15 "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py install --accept-alpha-license"; echo "exit=$?"
```

Progress is printed line by line and takes a while because it waits for Steam downloads. `exit=0` with an `installed` message means it worked.

On `exit=2`, read the reason it printed. If it is already installed, there is nothing to do. If it failed partway, the next `install` says "前回の導入が未完了です" (the previous install is unfinished): fix the cause, clean up with `uninstall` (step 7), then run `install` again.

### If Android VRChat is installed

It stops with `exit=42` and `android-present`. Nothing has been deleted at that point.

Removing the Android version can lose its local settings and data. Back up what you need, and only if you agree to the removal, run it again with `--uninstall-android-first` (the same as answering "Yes" in the EXE's warning). You can also remove it yourself in Steam and run the command above again.

```sh
ssh -o ServerAliveInterval=15 "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py install --accept-alpha-license --uninstall-android-first"
```

### 8 GiB swap [optional]

A safety net against running out of memory. It is not part of `install`, so run this after installing. It needs ext4 and 28 GiB free, and uses your `sudo` password. It lasts until the Frame restarts; after a restart, repeat only the second command.

```sh
ssh "$FRAME" "python3 -B $BASE/swap_admin.py prepare"
ssh -t "$FRAME" "cmp $BASE/staging/kit/swap_setup.py $BASE/swap_admin.py && sudo /usr/bin/python3 -I $BASE/swap_admin.py enable"
```

`cmp` confirms that the file about to run with administrator rights is identical to the one in the package. To repeat this after a restart, send the package again (step 3) first.

## 6. Clean up [recommended]

The unpacked files are not needed once installed. Delete them from the Frame:

```sh
ssh "$FRAME" "rm -rf $BASE/staging/kit"
```

Keep the `frame-setup` folder on the PC; you need it to uninstall.

## 7. Uninstall [when needed]

Quit VRChat completely, send and unpack the package again (step 3), then run the command below. In a new shell, set `FRAME` and `BASE` again at the top and run step 3 from inside the `frame-setup` folder.

```sh
ssh "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py uninstall"; echo "exit=$?"
```

`exit=43` means the swap created at install time is still active and must be turned off first. Do that, then run `uninstall` again.

```sh
ssh -t "$FRAME" "cmp $BASE/staging/kit/swap_setup.py $BASE/swap_admin.py && sudo /usr/bin/python3 -I $BASE/swap_admin.py disable"
```

Your launch options are restored and the dedicated runtime is removed. Your own prefix, with its sign-in data, stays on the Frame in `~/.local/share/frame-pcvr-easy/retained/` and is never deleted automatically. A later install creates a new prefix, so you sign in to VRChat again. The Steam game files and shared compatibility tools stay too. When finished, delete the unpacked files as in step 6.

## After installing

Start VRChat in VR mode from Steam on the Frame. In VRChat's graphics settings, set anti-aliasing to OFF and everything else to LOW. For more, see the [installation guide (Japanese)](../installer/README.ja.md).
