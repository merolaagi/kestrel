# Kestrel Desktop

Kestrel in its own window on your Mac, with a **test browser** agents can drive. Your Kestrel server keeps
everything: sign-in, budgets, audit and runs. The app adds what only a computer can do.

- **The app:** your Kestrel server's normal web UI, signed in the same way. Approvals that are waiting and failed test runs show as Mac notifications. A menu-bar icon shows whether the app is connected.
- **Test browser:** a separate browser on the right (⌘⇧B), with its own cookies and sign-ins. It is separate from the app and from Chrome or Safari, and has no access to the rest of the Mac.
  - An agent with a **Test browser** block opens, reads, clicks, types and scrolls in it, and takes screenshots. The screenshots appear in the run's Physiology and Timeline.
  - Downloads, camera, microphone and location are refused.
- **How steps reach it:** when someone runs an agent from the app, its browser steps go to *their* desktop through the server (`/api/desktop/next`, long-polling, so it works through the Cloudflare tunnel). If the app isn't open, the step tells the agent so.

## Run it

```
cd desktop
npm install
npm start
```

Build `Kestrel.app` (ad-hoc signed, for your own Macs):

```
npm run dist
ditto dist/mac-arm64/Kestrel.app /Applications/Kestrel.app
```

The first launch asks for the server address (default `https://kestrel.fueldeskpro.com`). Change it later with Kestrel › Change server. To use a server without asking, set `KESTREL_SERVER`, for example `KESTREL_SERVER=http://127.0.0.1:8740 npm start`.

**Sharing with other people:** sign and notarize the app with an Apple Developer ID. Set `mac.identity` to your certificate and turn `hardenedRuntime` back on with the entitlements in `build/`.

## Sandbox

The Sandbox tab (⌘⇧X) runs the **Linux sandbox** block's steps: one throwaway machine per agent run, removed when the run ends.

- **Runtime:** install Apple's `container` tool (macOS 26, Apple silicon: github.com/apple/container/releases), or Docker Desktop, OrbStack or Colima. The app finds it in `/usr/local/bin`, `/opt/homebrew/bin` or OrbStack's folder.
  - With Apple's tool, press **Start it** the first time. The first start downloads a Linux kernel.
- **Shared folders:** share them in the tab. They're mounted read-only at `/mnt/<name>`, and blocks refer to them by name.
- **Run folders:** each run's files are kept under `~/Library/Application Support/Kestrel/sandbox/<run>`. The Files button opens them, and the last 20 runs are kept.
- **Network "only the allowed sites":** uses a proxy inside the app, which listens on a random port and needs a per-run password.
