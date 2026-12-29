# PartyBox Remote

**Control a JBL PartyBox over Bluetooth from a Linux phone: offline, no
account, no statistics.**

One Python file (GTK 4, BlueZ over D-Bus), no extra packages. Written from
the protocol of the Android app "JBL PartyBox" 3.14.20 (`com.jbl.partybox`).

```
partybox-remote.py                 the app
install.sh                         installs it for the current user
org.magi.partyboxRemote.desktop    menu entry
```

```
./install.sh                       on the phone
partybox-remote --demo             try it with a simulated speaker
partybox-remote --debug            print every frame sent and received
partybox-remote --selftest         check the protocol code
```

Pair and connect the speaker as for music (Settings, Bluetooth), then open
the app: it connects to the paired speaker by itself.

![PartyBox Remote with its simulated speaker](screenshot.png)

Used with a PartyBox Club 120 (firmware 2.7.0) on a Poco F1 running Fedora.
Checked frame by frame on that speaker: connecting, reading every value,
volume, the equalizer (presets and own setting), one DJ voice and two DJ
filters. Without a microphone connected the Club 120 refuses microphone
level changes (confirmation with status `ff`), so those are read but not
yet changed on a real speaker. Everything else follows the Android app's
code; other models are untested.

The speaker takes **one** control connection. While the app is connected,
no second program gets through, and a connection request that is given up
early can block the speaker until the Bluetooth link is made anew: the
start page has a "Reconnect Bluetooth" button for that.

## What it does

- lists the paired PartyBoxes, connects to the last one (or the only one)
- name, model, firmware, serial number, battery and charging
- play / pause, previous, next, mute, volume (0 to 32)
  (play / pause / previous / next go straight to the players on this phone
  over MPRIS; only when none is there, through the speaker. Through the
  speaker they come back as Bluetooth media keys, which BlueZ gives to the
  player that registered first: with Firefox and mpv open, the wrong one.
  mpv needs the `mpv-mpris` plugin to be a player at all)
- bass boost: off, 1, 2
- equalizer: Signature, Movie, Vocal, Chill and an own setting (Club 120 and
  Stage 320: five bands from -6 to 6; 520, 720, Encore 2, Encore Essential 2
  and On-The-Go 2: seven bands from -12 to 12, **not tried on such a speaker**)
- karaoke: microphone bass, treble and echo, whether a microphone is
  connected, battery of JBL wireless microphones; tone shift and vocal
  removal on speakers that report them
- lights: on / off, pattern, colour loop or one fixed colour, and the
  light elements the speaker reports (strobe, figure 8, stars ...)
- DJ sounds (horn, clapping, scratch ...), DJ voices, DJ filters (levels 1 to 4)
- button sounds on / off, rename, power off

Sections appear only when the speaker reports the matching values.

Left out: sensitivity and equalizer of the JBL wireless microphones, the
vocal removal amount, stereo pairs / Auracast, firmware update. Where a
value range is not clear from the code, nothing is guessed.

The app never opens a network connection. It writes one file,
`~/.config/partybox-remote/speaker` (the speaker used last).

## Protocol

GATT service `65786365-6c70-6f69-6e74-2e636f6d0000`:
write to `...0002` (with response), notifications from `...0001`.

**The app reaches it over the classic (audio) connection**, not over
Bluetooth LE: it opens L2CAP channel 31 (ATT) to the paired address and
speaks the few ATT requests itself (read by type, find information, write,
notifications). No root needed.

Why not LE with BlueZ (5.88): the speaker advertises under a random address
that changes every few minutes, refuses LE pairing ("Authentication
Failed"), and the LE link is cut about half a second after the services are
read, with or without the audio connection. Its LE advertisement
(manufacturer data of company 0x0ECB) carries the product id and the
classic address.

A frame is `AA <command> <length> <payload>`, no checksum. Most payloads
start with the device index (0 = the speaker itself, 1 = the second one of
a pair), followed by `<token> <length> <value>` groups. The speaker
confirms a "set" with command `00` and payload `<command> <status>`.

| send | answer | what |
|------|--------|------|
| `11` | `12` | device info (may come in two frames): `c1` name (the Club 120 does not send it), `31` product id, `41` firmware, `40` serial, `33` battery (bit 7 charging, low 7 bits percent, `f0` = mains without battery) |
| `13` + `00 c1 <n> <name>` | `00` | rename |
| `41` | `42` | player: `41` status (1 pause, 2 play), `42` volume, `43` mute, `44` song, `45` artist |
| `43` + `00 41 01 <1 pause, 2 play, 3 previous, 4 next>` | `00` | player keys |
| `43` + `00 42 01 <0..32>` / `00 43 01 <0, 1>` | `00` | volume / mute |
| `61` | `62 <0, 1, 2>` | bass boost |
| `63 <0, 1, 2>` | `00` | set bass boost |
| `31` | `32` | lights: `31` pattern, `32` colour (r g b), `36` colour mode (0 loop, 1 fixed), `99` main switch, `4a` patterns the speaker has, `33 38 39 40 41 42 43 44` light elements |
| `33` + `00 31 01 <pattern>` | `00` | pattern (1 rock, 2 neon, 3 club, 4 flow, 5 ripple, 6 cross, 7 flash, 9 loop, 10 bounce, 11 trim, 12 switch, 13 freeze, 0 off) |
| `33` + `00 99 01 <0, 1>` | `00` | lights off / on |
| `33` + `00 36 01 00` | `00` | colour loop |
| `33` + `00 36 01 01 32 03 <r g b>` | `00` | one fixed colour |
| `33` + `00 <element> 01 <0, 1>` | `00` | light element: 51 strobe, 56 figure 8, 57 side ring, 64 stripe, 65 stars, 66 strobe up, 67 strobe down, 68 edge |
| `e1` | `e2` | equalizer, **two-byte length** (`AA e1 00 00`): active setting (6 signature, 10 movie, 3 vocal, 11 chill, `c1`/`c2` own), then the own setting: `c1 <steps> <count>` + `<band> <level>` per band, or `c2 <count> <sample rate>` + 13 bytes per band |
| `e3` + `<setting> <count> <sample rate, 4 bytes>` + per band `<type> <gain> <frequency> <Q>` (big-endian floats) | `00` | choose a preset: the app sends the preset's filter bands |
| `e3` + `c1 <steps> <count>` + `<band> <level>` per band | `00` | own setting (five-band speakers) |
| `71` | `72 <bass> <treble> <echo>` | microphone levels: 0 to 12 on newer models and firmware (bass and treble: 6 is the middle), else 0 to 6 |
| `73 <1 bass, 2 treble, 3 echo> <level>` | `00`, then `74 <which> <level>` | set a microphone level |
| `c1` | `c2 <n>` or `c3 ...` | microphone connected (n > 0); `c3` for wireless microphones: `54`/`55` battery, `56` connected |
| `13` + `00 59 01 <-5..5>` | `00` | tone shift (device info token `59`) |
| `13` + `00 5a 01 <0, 1>` | `00` | vocal removal (device info token `5a`) |
| `55 <1..19>` | `00` | DJ sound |
| `56 <voice>` | `00` | DJ voice: 19 let's go, 16 hands up, 15 hey, 14 party, 18 jump |
| `57 <filter> <0..4>` | `00` | DJ filter while music plays: 1 repeater, 2 filter, 3 gater, 4 echo, 5 wipe out; level 0 = off (the Android app sends it when the finger lifts) |
| `51` | `52 <a> <b> <c>` | the sounds on the speaker's three DJ buttons (not used) |
| `f1` | `f2 <0, 1>` | button sounds |
| `f3 <0, 1>` | | set button sounds |
| `03 04` | | power off |

Other commands seen in the Android app, not used here: `a1` feature list,
`9d` battery details, `91`/`93` simple equalizer (older models),
`d1`/`d3` wireless microphone settings, `b1`/`b3`
usage counters (see below).

## What the Android app sends home

Read from the decompiled code of version 3.14.20, not from captured
traffic: what the code can do, not a record of what was sent.

- **Usage counters kept by the speaker itself.** The speaker counts about
  200 things: how often and how long each volume step, light pattern,
  input, button, knob, microphone, DJ sound and charging mode was used.
  The app fetches them over Bluetooth (commands `b1` / `b3`) and uploads
  them to `https://bluetooth-events.onecloud.harman.com/v1/devices`, and
  for older models also to an Amazon Kinesis stream. The upload carries
  the speaker's Bluetooth address (plain and as SHA-256), its serial
  number, product id, colour, firmware version, the battery pack serial
  numbers, the phone's brand, model and Android version, and the app's
  Firebase id. It runs when a speaker disconnects.
- **Google Firebase**: Analytics (events for many actions, with model
  name, firmware version and a device id), Crashlytics, Remote Config,
  Cloud Messaging and Installations, project `jblpartyboxprod`. The
  manifest also asks for the advertising id (`AD_ID`).
- These start after the licence screen is accepted; no separate switch
  for them was found in the code.
- **Before that screen**, at every start, the app already sets up the download
  of its configuration and legal texts from `appstorage.onecloud.harman.com` and
  `storage.harman.com`.
- **Firmware updates** are looked up on `appstorage.onecloud.harman.com`
  and a second address stored encrypted in a native library
  (`libamazonjniutil.so`, together with the API keys).
- Also inside: the Spotify SDK, an in-app rating prompt steered by Remote
  Config, and permissions for location, notifications and storage.

The usage counters stay in the speaker whether or not an app collects
them. PartyBox Remote never asks for them.

## Not affiliated

This is an independent program, not made or endorsed by JBL or Harman.
The names are used only to say which speakers it talks to.
