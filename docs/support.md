# LumaBadger Player support

Email [support@lumabadger.org](mailto:support@lumabadger.org) for help with
LumaBadger Player or questions about privacy. Please leave out pairing PINs,
access tokens, private addresses and media names.

## Troubleshooting

LumaBadger Player requires a fresh installation. Pair with
[LumaBadger Server](install.md) using a new PIN.
The player leaves OpenVideo data untouched. Download media again in the new app.

- **Can't connect** — Check that the server is running, allow Local Network
  access for discovery, or enter the server address manually. Request a new
  PIN from the server administrator if pairing has expired.
- **Can't play a file** — Try another file and check the server's media folder
  permissions and FFmpeg status. Include the file format and playback mode
  when reporting a problem.
- **Missing offline file** — Check Downloads, free space and the connected
  server. Files marked Local only can be played locally. Start a fresh
  download from Browse to associate a file with a server.

## Reporting a problem

Include the app and server versions, device model, OS version and steps to
reproduce the issue. You can also [open a public GitHub issue](https://github.com/LumaBadger/lumabadger-ios/issues)
for non-sensitive bugs. Report vulnerabilities privately using the
[security policy](https://github.com/LumaBadger/lumabadger-ios/blob/master/SECURITY.md).
