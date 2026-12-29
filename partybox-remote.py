#!/usr/bin/python3
"""PartyBox Remote: control a JBL PartyBox speaker over Bluetooth.

Volume, play/pause, bass boost, equalizer, karaoke, light show, DJ sounds, voices and filters,
battery, rename, power off. Talks to the speaker only: no internet, no accounts, no
statistics. The protocol is described in README.md.

  partybox-remote.py            the app
  partybox-remote.py --demo     the app with a simulated speaker
  partybox-remote.py --debug    print every frame sent and received
  partybox-remote.py --selftest check the protocol code (no Bluetooth, no window)
"""
import os
import socket
import struct
import sys
import threading

# ---------------------------------------------------------------- protocol

# characteristics of the control service 65786365-6c70-6f69-6e74-2e636f6d0000
NOTIFY = "65786365-6c70-6f69-6e74-2e636f6d0001"     # speaker -> phone
WRITE = "65786365-6c70-6f69-6e74-2e636f6d0002"      # phone -> speaker
ATT_PSM = 31                                        # GATT over the classic connection
ATT_ERROR, ATT_WRITE, ATT_WRITTEN, ATT_NOTIFY = 0x01, 0x12, 0x13, 0x1B

HEAD = 0xAA
ACK = 0x00
POWER, REQ_INFO, INFO, SET_INFO = 0x03, 0x11, 0x12, 0x13
REQ_LIGHT, LIGHT, SET_LIGHT = 0x31, 0x32, 0x33
REQ_PLAYER, PLAYER, SET_PLAYER = 0x41, 0x42, 0x43
DJ_TONE, DJ_VOICE, DJ_FILTER = 0x55, 0x56, 0x57
FILTER_MAX = 4
REQ_KARAOKE, KARAOKE, SET_KARAOKE, KARAOKE_CHANGED = 0x71, 0x72, 0x73, 0x74
MIC_BASS, MIC_TREBLE, MIC_ECHO = 1, 2, 3
REQ_MIC, MIC, WIRELESS_MIC = 0xC1, 0xC2, 0xC3
TONE_SHIFT, VOCAL_REMOVAL = 0x59, 0x5A              # device info tokens, set with SET_INFO
REQ_BASS, BASS, SET_BASS = 0x61, 0x62, 0x63
REQ_TONE, TONE, SET_TONE = 0xF1, 0xF2, 0xF3
REQ_EQ, EQ, SET_EQ = 0xE1, 0xE2, 0xE3              # these three have a two-byte length
LONG = (REQ_EQ, EQ, SET_EQ)

PAUSE, PLAY, PREVIOUS, NEXT = 1, 2, 3, 4
VOLUME_MAX = 32

MODELS = {"1f61": "PartyBox 710", "1f5f": "PartyBox 110", "1f5d": "PartyBox 310",
          "2063": "PartyBox Encore Essential", "2062": "PartyBox Encore",
          "20dd": "PartyBox Stage 320", "20e2": "PartyBox Club 120",
          "2118": "PartyBox Encore 2", "2120": "PartyBox 520",
          "212e": "PartyBox Encore Essential 2", "2156": "PartyBox 720",
          "215b": "PartyBox On-The-Go 2", "2095": "PartyBox Ultimate"}

PATTERNS = {1: "Rock", 2: "Neon", 3: "Club", 4: "Flow", 5: "Ripple", 6: "Cross",
            7: "Flash", 9: "Loop", 10: "Bounce", 11: "Trim", 12: "Switch", 13: "Freeze"}
# light status token -> (element id used to switch it, name)
ELEMENTS = {0x33: (51, "Strobe"), 0x38: (56, "Figure 8"), 0x39: (57, "Side ring"),
            0x40: (64, "Stripe"), 0x41: (65, "Stars"), 0x42: (66, "Strobe up"),
            0x43: (67, "Strobe down"), 0x44: (68, "Edge")}
SOUNDS = {1: "Horn", 2: "Clapping", 3: "Scratch 1", 4: "Scratch 2", 5: "Scratch 3",
          6: "Barking", 7: "Like", 8: "Boo", 9: "Ready", 10: "Disco 1", 11: "Disco 2",
          12: "Disco 3", 13: "Game", 14: "Party", 15: "Hey", 16: "Hands up",
          17: "1 2 3", 18: "Jump", 19: "Let's go"}
# Equalizer presets, from the Android app's files. Per band: filter type (0 low
# shelf, 1 peak, 2 high shelf, 3 low pass), frequency in Hz, gain in dB, Q.
EQ_RATE = 48000
EQ_NAMES = {6: "Signature", 10: "Movie", 3: "Vocal", 11: "Chill"}
EQ_FIVE = {     # Club 120, Stage 320: own setting = five levels from -6 to 6
    6: ((1, 100, 0, 1), (1, 1000, 0, 1), (1, 2000, 0, 1), (1, 7000, 0, 1), (1, 10000, 0, 1)),
    10: ((0, 150, 3, .7), (1, 200, 0, 1), (1, 1000, 0, 1), (1, 2000, 0, 1), (2, 5000, 2.5, .5)),
    3: ((0, 80, -5, .5), (1, 1000, 4, 1), (1, 4000, 4, 1), (1, 9000, -2, .7), (3, 9000, 0, .7)),
    11: ((0, 200, -4, .5), (1, 1000, 0, 1), (1, 1500, -3, 1), (2, 6000, -3, .5), (3, 10000, 0, .7))}
EQ_SEVEN = {    # 520, 720, Encore 2, Encore Essential 2, On-The-Go 2: own setting = seven bands
    6: ((0, 125, 0, .707), (1, 250, 0, 2), (1, 500, 0, 2), (1, 1000, 0, 2), (1, 2000, 0, 2),
        (1, 4000, 0, 2), (2, 10000, 0, 1)),
    10: ((0, 150, 3, .7), (1, 250, 0, 2), (1, 500, 0, 2), (1, 1000, 0, 2), (1, 2000, 0, 2),
         (1, 4000, 0, 2), (2, 5000, 2.5, .5)),
    3: ((0, 80, -5, .5), (1, 250, 0, 2), (1, 500, 0, 2), (1, 1000, 4, 1), (1, 9000, -2, .7),
        (1, 4000, 4, 1), (3, 9000, 0, .7)),
    11: ((0, 200, -4, .5), (1, 250, 0, 2), (1, 500, 0, 2), (1, 1000, 0, 2), (1, 1500, -3, 1),
         (3, 10000, 0, .7), (2, 6000, -3, .5)),
    0xC2: ((0, 125, 0, .707), (1, 250, 0, 2), (1, 500, 0, 2), (1, 1000, 0, 2), (1, 2000, 0, 2),
           (1, 4000, 0, 2), (2, 8000, 0, .707))}
EQ_MODELS = {"20e2": EQ_FIVE, "20dd": EQ_FIVE, "2118": EQ_SEVEN, "2120": EQ_SEVEN,
             "212e": EQ_SEVEN, "2156": EQ_SEVEN, "215b": EQ_SEVEN}
OWN_FIVE, OWN_SEVEN = 0xC1, 0xC2       # the two kinds of own setting

VOICES = {19: "Let's go", 16: "Hands up", 15: "Hey", 14: "Party", 18: "Jump"}
FILTERS = {1: "Repeater", 2: "Filter", 3: "Gater", 4: "Echo", 5: "Wipe out"}

COLOURS = ("#ff0000", "#ff7a00", "#ffd800", "#00d040", "#00d0d0", "#0060ff",
           "#8a2be2", "#ff00a0", "#ffffff")


def mic_steps(pid, firmware):
    """Highest microphone bass / treble / echo level: 12 on newer models and
    firmware, else 6 (the Android app's rule, with its text comparison)."""
    if pid in ("1f61", "2118", "2120", "212e", "2156", "215b", "216a", "2173", "2062", "2063"):
        return 12
    newer = {"20dd": "2.0.0", "20e2": "1.9.0"}.get(pid)
    return 12 if newer and firmware and newer < firmware else 6


def frame(command, payload=b""):
    if command in LONG:
        return bytes((HEAD, command, len(payload) >> 8, len(payload) & 255)) + bytes(payload)
    return bytes((HEAD, command, len(payload))) + bytes(payload)


class Reader:
    """Cuts the notification stream into (command, payload) frames."""

    def __init__(self):
        self.buf = b""

    def feed(self, data):
        self.buf += bytes(data)
        out = []
        while self.buf:
            if self.buf[0] != HEAD:
                self.buf = self.buf[1:]         # not a frame start: skip
                continue
            if len(self.buf) > 3 and self.buf[1] in LONG:
                # long frame: the rest of the notification, as the Android app takes it
                out.append((self.buf[1], self.buf[4:]))
                self.buf = b""
                break
            if len(self.buf) < 3 or len(self.buf) < 3 + self.buf[2]:
                break                           # the rest comes with the next notification
            n = self.buf[2]
            out.append((self.buf[1], self.buf[3:3 + n]))
            self.buf = self.buf[3 + n:]
        return out


def tokens(data):
    """token, length, value ... -> {token: value}"""
    out, i = {}, 0
    while i + 2 <= len(data):
        n = data[i + 1]
        out[data[i]] = data[i + 2:i + 2 + n]
        i += 2 + n
    return out


def text(value):
    return bytes(value).decode("utf-8", "replace").strip("\0 ")


class Speaker:
    """What the speaker told us. Empty until it answers; None = not reported."""

    def __init__(self):
        self.name = self.model = self.firmware = self.serial = self.pid = None
        self.mic_bass = self.mic_treble = self.mic_echo = None
        self.mic = None             # > 0: a microphone is connected
        self.mic_batteries = {}     # wireless microphone number -> (percent, charging)
        self.tone_shift = self.vocal_removal = None
        self.refused = None         # command the speaker refused last
        self.eq = None              # active equalizer setting (EQ_NAMES key, OWN_FIVE, OWN_SEVEN)
        self.eq_own = None          # which kind of own setting the speaker has
        self.eq_levels = None       # the own setting, in steps
        self.eq_scope = 6           # its steps go from -scope to scope
        self.battery = self.charging = self.mains_only = None
        self.status = self.volume = self.mute = self.song = self.artist = None
        self.bass = self.feedback = None
        self.pattern = self.colour = self.colour_loop = self.lights = None
        self.patterns = None        # ids the speaker says it has
        self.elements = {}          # token -> on

    def take(self, command, data):
        """Apply one received frame; True if something may have changed."""
        if command == INFO and len(data) > 1 and data[0] == 0:
            t = tokens(data[1:])
            if 0xC1 in t:
                self.name = text(t[0xC1])
            if 0x31 in t:
                pid = self.pid = t[0x31].hex()
                self.model = MODELS.get(pid) or MODELS.get(t[0x31][::-1].hex()) or pid
            if 0x41 in t and t[0x41]:
                self.firmware = ".".join(str(b) for b in t[0x41])
            if 0x40 in t:
                self.serial = text(t[0x40])
            if TONE_SHIFT in t and t[TONE_SHIFT]:
                b = t[TONE_SHIFT][0]
                self.tone_shift = b - 256 if b > 127 else b
            if VOCAL_REMOVAL in t and t[VOCAL_REMOVAL]:
                self.vocal_removal = t[VOCAL_REMOVAL][0] == 1
            if 0x33 in t and t[0x33]:
                b = t[0x33][0]
                self.mains_only = b == 0xF0     # on mains, no battery fitted
                if not self.mains_only:
                    self.battery, self.charging = b & 0x7F, bool(b & 0x80)
        elif command == PLAYER and len(data) > 1:
            t = tokens(data[1:])
            if 0x41 in t and t[0x41]:
                self.status = t[0x41][0]
            if 0x42 in t and t[0x42]:
                self.volume = t[0x42][0]
            if 0x43 in t and t[0x43]:
                self.mute = t[0x43][0] == 1
            if 0x44 in t:
                self.song = text(t[0x44])
            if 0x45 in t:
                self.artist = text(t[0x45])
        elif command == LIGHT and len(data) > 1:
            t = tokens(data[1:])
            if 0x31 in t and t[0x31]:
                self.pattern = t[0x31][0]
            if 0x32 in t and len(t[0x32]) >= 3:
                self.colour = tuple(t[0x32][:3])
            if 0x36 in t and t[0x36]:
                self.colour_loop = t[0x36][0] == 0
            if 0x99 in t and t[0x99]:
                self.lights = t[0x99][0] == 1
            if 0x4A in t:
                self.patterns = [p for p in t[0x4A] if p in PATTERNS]
            for token in ELEMENTS:
                if token in t and t[token]:
                    self.elements[token] = t[token][0] == 1
        elif command == BASS and data:
            self.bass = data[0]
        elif command == KARAOKE and len(data) >= 3:
            self.mic_bass, self.mic_treble, self.mic_echo = data[:3]
        elif command == KARAOKE_CHANGED and len(data) >= 2:
            if data[0] == MIC_BASS:
                self.mic_bass = data[1]
            elif data[0] == MIC_TREBLE:
                self.mic_treble = data[1]
            elif data[0] == MIC_ECHO:
                self.mic_echo = data[1]
        elif command == MIC and data:
            self.mic, self.mic_batteries = data[0], {}
        elif command == WIRELESS_MIC and data:
            # after the first byte: token, length, value; anything else is skipped
            self.mic_batteries, i = {}, 1
            while i + 2 < len(data):
                token, n = data[i], data[i + 1]
                if token in (0x54, 0x55) and n == 1 and data[i + 2] != 0xF0:
                    self.mic_batteries[token - 0x53] = (data[i + 2] & 0x7F, bool(data[i + 2] & 0x80))
                elif token == 0x56 and n == 1:
                    self.mic = data[i + 2]
                i += 2 + n if token in range(0x51, 0x63) and n in (1, 3) else 1
        elif command == ACK and len(data) >= 2:
            self.refused = data[0] if data[1] else None
        elif command == EQ and data:
            self.eq = data[0]
            if len(data) >= 7 and data[1] == OWN_SEVEN:
                # count, sample rate, then per band: type, gain, frequency, Q (floats)
                levels = []
                for n in range(data[2]):
                    at = 8 + 13 * n
                    if at + 4 > len(data):
                        break
                    gain = struct.unpack_from(">f", data, at)[0]
                    levels.append(int(gain / (0.75 if gain < 0 and n == 0 else 0.5)))
                self.eq_own, self.eq_levels, self.eq_scope = OWN_SEVEN, levels, 12
            elif len(data) >= 7 and data[1] == OWN_FIVE:
                # steps, count, then per band: number, level
                levels = [b - 256 if b > 127 else b for b in data[5::2][:data[3]]]
                self.eq_own, self.eq_levels, self.eq_scope = OWN_FIVE, levels, data[2] or 6
        elif command == TONE and data:
            self.feedback = data[0] == 1
        else:
            return False
        return True


# requests sent after connecting
HELLO = (frame(REQ_INFO), frame(REQ_PLAYER), frame(REQ_LIGHT), frame(REQ_BASS),
         frame(REQ_TONE), frame(REQ_EQ), frame(REQ_KARAOKE), frame(REQ_MIC))


def eq_bands(bands):
    out = bytes((len(bands),)) + struct.pack(">i", EQ_RATE)
    for kind, frequency, gain, q in bands:
        out += struct.pack(">Bfff", kind, gain, frequency, q)
    return out


def set_eq_preset(setting, bands):
    return frame(SET_EQ, bytes((setting,)) + eq_bands(bands))


def set_eq_own(kind, levels, scope, bands=None):
    """The own setting. Five-level kind: the levels. Seven-band kind: the bands with
    half a dB per step (three quarters for the lowest band when it is lowered)."""
    if kind == OWN_SEVEN:
        return set_eq_preset(OWN_SEVEN, [
            (k, f, lev * (0.75 if lev < 0 and n == 0 else 0.5), q)
            for n, ((k, f, _g, q), lev) in enumerate(zip(bands, levels))])
    body = bytes((OWN_FIVE, scope, len(levels)))
    for n, level in enumerate(levels):
        body += bytes((n + 1, level & 255))
    return frame(SET_EQ, body)


def set_player(token, value):
    return frame(SET_PLAYER, (0, token, 1, value))


def set_light(*body):
    return frame(SET_LIGHT, (0,) + body)


def set_name(name):
    raw = name.encode()[:24]
    return frame(SET_INFO, bytes((0, 0xC1, len(raw))) + raw)


class Demo:
    """A simulated speaker: answers like a PartyBox, for --demo and --selftest."""

    def __init__(self):
        self.name, self.volume, self.status, self.mute = b"Demo PartyBox", 12, PLAY, 0
        self.bass, self.feedback, self.pattern, self.loop, self.on = 1, 1, 2, 0, 1
        self.rgb, self.strobe = (0, 96, 255), 0
        self.eq, self.levels = 6, [0, 2, 0, -1, 3]
        self.karaoke, self.shift = [6, 6, 4], 0

    def answer(self, data):
        command, body = data[1], bytes(data[3:])
        if command == REQ_INFO:
            return [frame(INFO, b"\0" + bytes((0xC1, len(self.name))) + self.name
                          + bytes((0x31, 2, 0x20, 0xDD, 0x41, 3, 24, 5, 1, TONE_SHIFT, 1, self.shift,
                                   0x33, 1, 0x80 | 73, 0x40, 4)) + b"DEMO")]
        if command == REQ_PLAYER:
            return [frame(PLAYER, bytes((0, 0x41, 1, self.status, 0x42, 1, self.volume,
                                         0x43, 1, self.mute, 0x44, 4)) + b"Song"
                          + bytes((0x45, 6)) + b"Artist")]
        if command == REQ_LIGHT:
            return [frame(LIGHT, bytes((0, 0x31, 1, self.pattern, 0x32, 3, *self.rgb,
                                        0x36, 1, self.loop, 0x99, 1, self.on,
                                        0x33, 1, self.strobe, 0x4A, 5, 1, 2, 3, 4, 5)))]
        if command == REQ_BASS:
            return [frame(BASS, (self.bass,))]
        if command == REQ_TONE:
            return [frame(TONE, (self.feedback,))]
        if command == REQ_KARAOKE:
            return [frame(KARAOKE, self.karaoke)]
        if command == REQ_MIC:
            return [frame(WIRELESS_MIC, (0, 0x51, 3, 1, 2, 3, 0x54, 1, 80, 0x56, 1, 1))]
        if command == SET_KARAOKE:
            self.karaoke[body[0] - 1] = body[1]
        if command == SET_INFO and body[1] == TONE_SHIFT:
            self.shift = body[3]
        if command in (REQ_EQ, SET_EQ):
            body = bytes(data[4:])
            if command == SET_EQ:
                self.eq = body[0]
                if body[0] == OWN_FIVE:
                    self.levels = list(body[4::2])
            own = bytes((OWN_FIVE, 6, 5))
            for n, level in enumerate(self.levels):
                own += bytes((n + 1, level & 255))
            return [frame(EQ, bytes((self.eq,)) + own)]
        if command == SET_PLAYER:
            t = tokens(body[1:])
            self.volume = t.get(0x42, (self.volume,))[0]
            self.mute = t.get(0x43, (self.mute,))[0]
            if t.get(0x41, (0,))[0] in (PLAY, PAUSE):
                self.status = t[0x41][0]
        elif command == SET_LIGHT:
            t = tokens(body[1:])
            self.pattern = t.get(0x31, (self.pattern,))[0]
            self.loop = t.get(0x36, (self.loop,))[0]
            self.on = t.get(0x99, (self.on,))[0]
            self.strobe = t.get(51, (self.strobe,))[0]
            self.rgb = tuple(t.get(0x32, self.rgb))
        elif command == SET_BASS:
            self.bass = body[0]
        elif command == SET_TONE:
            self.feedback = body[0]
        elif command == SET_INFO and body[1] == 0xC1:
            self.name = body[3:3 + body[2]]
        return [frame(ACK, (command, 0))]


def selftest():
    demo, speaker, reader = Demo(), Speaker(), Reader()

    def talk(data):
        raw = b"".join(demo.answer(data))
        for cut in (raw[:2], raw[2:]):          # replies may arrive in pieces
            for command, body in reader.feed(cut):
                speaker.take(command, body)

    assert frame(SET_PLAYER, (0, 0x42, 1, 20)) == bytes.fromhex("aa430400420114")
    assert set_light(0x36, 1, 1, 0x32, 3, 255, 0, 0) == bytes.fromhex("aa3309003601013203ff0000")
    assert frame(POWER, (4,)) == bytes.fromhex("aa030104")
    assert frame(DJ_VOICE, (15,)) == bytes.fromhex("aa56010f")
    assert frame(DJ_FILTER, (2, 1)) == bytes.fromhex("aa57020201")
    assert Reader().feed(b"\x01\x02" + frame(BASS, (2,)) + frame(TONE)) == [(BASS, b"\x02"), (TONE, b"")]
    for request in HELLO:
        talk(request)
    assert (speaker.name, speaker.model, speaker.firmware) == ("Demo PartyBox", "PartyBox Stage 320", "24.5.1")
    assert (speaker.battery, speaker.charging, speaker.serial) == (73, True, "DEMO")
    assert (speaker.volume, speaker.status, speaker.song, speaker.artist) == (12, PLAY, "Song", "Artist")
    assert (speaker.pattern, speaker.colour, speaker.colour_loop, speaker.lights) == (2, (0, 96, 255), True, True)
    assert speaker.patterns == [1, 2, 3, 4, 5] and speaker.elements == {0x33: False}
    assert (speaker.bass, speaker.feedback) == (1, True)
    for request in (set_player(0x42, 30), set_player(0x41, PAUSE), frame(SET_BASS, (2,)),
                    set_light(0x36, 1, 1, 0x32, 3, 255, 0, 0), set_light(51, 1, 1),
                    set_name("Küche"), frame(SET_TONE, (0,))):
        talk(request)
    for request in HELLO:
        talk(request)
    assert (speaker.eq, speaker.eq_own, speaker.eq_levels, speaker.eq_scope) == (6, OWN_FIVE, [0, 2, 0, -1, 3], 6)
    assert set_eq_own(OWN_FIVE, [0, 2, 0, -1, 3], 6) == bytes.fromhex("aae3000dc10605010002020300 04ff0503".replace(" ", ""))
    assert set_eq_preset(10, EQ_FIVE[10])[:23] == bytes.fromhex("aae300470a050000bb80" "00" "40400000" "43160000" "3f333333")
    talk(set_eq_own(OWN_FIVE, [-6, 0, 0, 0, 6], 6))
    assert (speaker.eq, speaker.eq_levels) == (OWN_FIVE, [-6, 0, 0, 0, 6])
    assert (speaker.mic_bass, speaker.mic_treble, speaker.mic_echo) == (6, 6, 4)
    assert (speaker.mic, speaker.mic_batteries, speaker.tone_shift) == (1, {1: (80, False)}, 0)
    talk(frame(SET_KARAOKE, (MIC_ECHO, 9)))
    talk(frame(SET_INFO, (0, TONE_SHIFT, 1, -3 & 255)))
    for request in HELLO:
        talk(request)
    assert (speaker.mic_echo, speaker.tone_shift, speaker.refused) == (9, -3, None)
    speaker.take(ACK, bytes((SET_KARAOKE, 0xFF)))       # what the Club 120 says without a microphone
    assert speaker.refused == SET_KARAOKE
    assert (mic_steps("20e2", "2.7.0"), mic_steps("20e2", "1.9.0"), mic_steps("1f5d", "9.9.9")) == (12, 6, 6)
    seven = Speaker()
    # the answer is the active setting followed by what a "set" carries
    seven.take(EQ, bytes((OWN_SEVEN,)) + set_eq_own(OWN_SEVEN, [-4, 0, 3, 0, 0, 0, 12], 12, EQ_SEVEN[OWN_SEVEN])[4:])
    assert (seven.eq, seven.eq_own, seven.eq_levels) == (OWN_SEVEN, OWN_SEVEN, [-4, 0, 3, 0, 0, 0, 12])
    assert (speaker.volume, speaker.status, speaker.bass) == (30, PAUSE, 2)
    assert (speaker.colour, speaker.colour_loop, speaker.elements) == ((255, 0, 0), False, {0x33: True})
    assert (speaker.name, speaker.feedback) == ("Küche", False)
    # frames a real PartyBox Club 120 (firmware 2.7.0) sent
    real = Speaker()
    for raw in ("aa123a00310220e23201013301193401013501003601003706000000000000380114390100"
                "41030207004201004301004402011 63c01003b0400000000".replace(" ", ""),
                "aa42140042010a43010046010a47010a410101440045 00".replace(" ", ""),
                "aa32330031010132030000003301003601003801013901004001014101014201014301014401"
                "0048010 04a0702090a0b0c0d08990100".replace(" ", ""),
                "aa620100", "aaf20100", "aa3400", "aae2000ec1c1060501fe02ff0300040005fe",
                "aa7203060606", "aac20100"):
        for command, body in Reader().feed(bytes.fromhex(raw)):
            real.take(command, body)
    assert (real.model, real.firmware, real.battery, real.charging) == ("PartyBox Club 120", "2.7.0", 25, False)
    assert (real.volume, real.status, real.mute, real.bass, real.feedback) == (10, PAUSE, False, 0, False)
    assert (real.pattern, real.lights, real.colour_loop) == (1, False, True)
    assert real.patterns == [2, 9, 10, 11, 12, 13] and len(real.elements) == 8
    assert (real.mic_bass, real.mic_treble, real.mic_echo, real.mic) == (6, 6, 6, 0)
    assert (real.eq, real.eq_own, real.eq_levels, real.eq_scope) == (OWN_FIVE, OWN_FIVE, [-2, -1, 0, 0, -2], 6)
    print("protocol ok")


if "--selftest" in sys.argv:
    selftest()
    sys.exit(0)

# ---------------------------------------------------------------- app

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gdk, Gio, GLib

APP_ID = "org.magi.partyboxRemote"
DEBUG = "--debug" in sys.argv
LAST = os.path.join(GLib.get_user_config_dir(), "partybox-remote", "speaker")

MPRIS = "org.mpris.MediaPlayer2"
BZ = "org.bluez"
DEVICE_IF = BZ + ".Device1"
OBJECTS = "org.freedesktop.DBus.ObjectManager"

CSS = """
window { background: #0a0a0e; color: #f3f3f6; }
.card { background: #15151b; border-radius: 22px; padding: 16px; }
.card.hero { background-image: linear-gradient(135deg, #2a1708, #15151b 70%); }
.title { font-size: 26px; font-weight: 800; }
.dim { color: #8d8d97; font-size: 13px; }
.head { font-size: 12px; font-weight: 700; letter-spacing: 1.5px; color: #8d8d97;
        text-transform: uppercase; }
.number { font-feature-settings: "tnum"; font-weight: 700; }
button { min-height: 48px; padding: 0 10px; background: #24242c; background-image: none;
         color: #f3f3f6; border: none; box-shadow: none; outline: none; border-radius: 14px;
         font-weight: 600; transition: background 120ms; }
button:active { background: #34343e; }
button.on { background-image: linear-gradient(135deg, #ff9a2e, #ff5a00); color: #1c0e00; }
button.on:active { background-image: linear-gradient(135deg, #ffb15c, #ff7a2e); }
button.chip { min-height: 42px; padding: 0 4px; border-radius: 21px; }
button.round { min-width: 54px; min-height: 54px; padding: 0; border-radius: 27px; }
button.round.play { min-width: 70px; min-height: 70px; border-radius: 35px; }
button.swatch { min-height: 42px; padding: 0; background: transparent; }
button.danger { background: #4a1518; color: #ffb4b4; }
.linked button { border-radius: 0; min-height: 42px; margin-left: 1px; padding: 0; }
.linked button:first-child { border-radius: 14px 0 0 14px; margin-left: 0; }
.linked button:last-child { border-radius: 0 14px 14px 0; }
scale { padding: 0; }
scale.horizontal { min-height: 44px; }
scale.vertical { min-width: 44px; }
scale trough { min-height: 8px; min-width: 8px; border-radius: 4px; background: #2a2a33; }
scale highlight { background-image: linear-gradient(90deg, #ff9a2e, #ff5a00); border-radius: 4px; }
scale.vertical highlight { background-image: linear-gradient(0deg, #ff9a2e, #ff5a00); }
scale slider { min-width: 28px; min-height: 28px; margin: -10px; background: #fff;
               border-radius: 14px; box-shadow: 0 1px 4px rgba(0, 0, 0, 0.6); }
scale mark indicator { min-width: 6px; min-height: 2px; color: #55555f; }
.eq { padding: 6px 0; }
.eq.idle scale highlight { background-image: none; background: #55555f; }
.eq.idle scale slider { background: #b8b8c0; }
entry { min-height: 48px; padding: 0 12px; background: #24242c; color: #f3f3f6; border: none;
        box-shadow: none; outline: none; border-radius: 14px; }
"""


def log(way, data):
    if DEBUG:
        print(way, bytes(data).hex(" "), file=sys.stderr, flush=True)


class DemoLink:
    """The simulated speaker behind the same calls as the Bluetooth link."""

    def __init__(self, app):
        self.app, self.demo, self.path = app, Demo(), "demo"

    def start(self):
        self.app.connected("demo")

    def send(self, data):
        log(">", data)
        for reply in self.demo.answer(data):
            GLib.timeout_add(30, self.app.received, reply)

    def disconnect(self):
        self.app.disconnected()


class Classic:
    """The control service over the paired classic (audio) connection: the GATT
    protocol (ATT) on L2CAP channel 31, spoken here directly.

    Not Bluetooth LE: the speaker refuses LE pairing with BlueZ and drops the LE
    link half a second after its services are read. Its LE address also changes
    every few minutes."""

    def __init__(self, app):
        self.app = app
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.path = None        # the speaker's address while connecting or connected
        self.sock = None
        self.tx = self.rx = self.watch = self.waiting = 0
        self.attempt = 0        # number of the connection attempt that counts
        self.devices = {}       # address -> BlueZ object path
        self.pending = []       # frames to write: ATT allows one request at a time

    def start(self):
        self.app.list_speakers()

    def speakers(self, done):
        """[(address, name, address)] of the paired Harman speakers."""
        def finish(bus, res):
            try:
                objects = bus.call_finish(res).unpack()[0]
            except GLib.Error as e:
                self.app.say("Bluetooth: " + e.message)
                objects = {}
            found = []
            for path, ifaces in objects.items():
                dev = ifaces.get(DEVICE_IF)
                if not dev or not dev.get("Paired"):
                    continue
                name = dev.get("Alias") or dev.get("Name") or dev["Address"]
                if (dev.get("Modalias", "").lower().startswith("bluetooth:v0ecb")
                        or "partybox" in name.lower()):
                    found.append((dev["Address"], name, dev["Address"]))
                    self.devices[dev["Address"]] = path
            done(sorted(found, key=lambda s: s[1]))
        self.bus.call(BZ, "/", OBJECTS, "GetManagedObjects", None, None,
                      Gio.DBusCallFlags.NONE, 15000, None, finish)

    def relink(self, address, done):
        """Drop the whole Bluetooth link to the speaker and make it again: clears a
        control connection that hangs. The music stops for a few seconds."""
        path = self.devices.get(address)
        self.close()
        if not path:
            done()
            return

        def call(method, then):
            self.bus.call(BZ, path, DEVICE_IF, method, None, None, Gio.DBusCallFlags.NONE,
                          30000, None, lambda bus, res: (self.finish(bus, res), then()))
        call("Disconnect", lambda: GLib.timeout_add_seconds(
            3, lambda: call("Connect", lambda: GLib.timeout_add_seconds(2, done) and None) and False))

    @staticmethod
    def finish(bus, res):
        try:
            bus.call_finish(res)
        except GLib.Error:
            pass

    def connect(self, address):
        """One attempt at a time: the speaker takes a single control connection, and
        a second attempt would end in a timeout that looks like a failure."""
        if self.path:
            return
        self.path = address
        self.attempt += 1
        threading.Thread(target=self.open, args=(address, self.attempt), daemon=True).start()

    @staticmethod
    def request(sock, pdu):
        """One ATT request and its answer (notifications in between are skipped)."""
        sock.send(pdu)
        while True:
            data = sock.recv(1024)
            if not data:
                raise OSError("the speaker closed the connection")
            if data[0] != ATT_NOTIFY:
                return data

    def open(self, address, number):
        """Worker thread: connect and find the two characteristics."""
        sock = None
        try:
            # One request, waited for to its end (the kernel gives up after 40 s).
            # Giving up earlier leaves the request with the speaker: if it accepts it
            # later, the speaker's only control connection is taken by nobody, and
            # nothing connects until the Bluetooth link is made anew.
            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET,
                                 socket.BTPROTO_L2CAP)
            sock.connect((address, ATT_PSM))
            sock.settimeout(12)
            if self.attempt != number:
                raise OSError("given up")
            chars, start = [], 1        # (declaration handle, value handle, uuid)
            while start <= 0xFFFF:      # read by type: characteristic declarations
                data = self.request(sock, struct.pack("<BHHH", 0x08, start, 0xFFFF, 0x2803))
                if data[0] != 0x09 or data[1] < 7:
                    break
                for i in range(2, len(data) - data[1] + 1, data[1]):
                    handle, value = struct.unpack_from("<HxH", data, i)
                    chars.append((handle, value, data[i + 5:i + data[1]][::-1].hex()))
                    start = handle + 1
            rx = tx = ccc = 0
            for n, (handle, value, uuid) in enumerate(chars):
                if uuid == WRITE.replace("-", ""):
                    tx = value
                elif uuid == NOTIFY.replace("-", ""):
                    rx, ccc = value, value + 1
                    end = chars[n + 1][0] - 1 if n + 1 < len(chars) else 0xFFFF
                    # find information: where the "notifications on" switch is
                    data = self.request(sock, struct.pack("<BHH", 0x04, value + 1, end))
                    if data[0] == 0x05 and data[1] == 1:
                        for i in range(2, len(data) - 3, 4):
                            h, u = struct.unpack_from("<HH", data, i)
                            if u == 0x2902:
                                ccc = h
            if not (rx and tx):
                raise OSError("this device has no PartyBox control service")
            if self.request(sock, struct.pack("<BHH", ATT_WRITE, ccc, 1))[0] != ATT_WRITTEN:
                raise OSError("the speaker does not send notifications")
        except OSError as e:
            if sock:
                sock.close()
            GLib.idle_add(self.failed, number, e.strerror or str(e))
            return
        GLib.idle_add(self.opened, number, address, sock, rx, tx)

    def failed(self, number, why):
        if number == self.attempt and not self.sock:
            self.close()
            self.app.say("Could not connect: " + why)
            self.app.disconnected()
        return False

    def opened(self, number, address, sock, rx, tx):
        if number != self.attempt or self.sock:     # given up meanwhile
            sock.close()
            return False
        self.sock, self.rx, self.tx, self.pending = sock, rx, tx, []
        self.watch = GLib.io_add_watch(sock.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                                       self.on_data)
        self.app.connected(address)
        return False

    def on_data(self, _fd, condition):
        try:
            data = self.sock.recv(1024) if condition & GLib.IO_IN else b""
        except OSError:
            data = b""
        if not data:
            self.watch = 0
            self.close()
            self.app.say("Connection lost")
            self.app.disconnected()
            return False
        if data[0] == ATT_NOTIFY and len(data) > 3:
            if struct.unpack_from("<H", data, 1)[0] == self.rx:
                self.app.received(data[3:])
        elif data[0] in (ATT_WRITTEN, ATT_ERROR):
            if data[0] == ATT_ERROR:
                log("!", data)
            self.next()
        return True

    def send(self, data):
        self.pending.append(bytes(data))
        if not self.waiting:
            self.next()

    def next(self):
        """Write the next frame; the one after it goes when this one is confirmed."""
        if self.waiting:
            GLib.source_remove(self.waiting)
            self.waiting = 0
        if self.pending and self.sock:
            data = self.pending.pop(0)
            log(">", data)
            try:
                self.sock.send(struct.pack("<BH", ATT_WRITE, self.tx) + data)
                self.waiting = GLib.timeout_add(1500, self.overdue)
            except OSError:
                pass                    # on_data notices the lost connection

    def overdue(self):
        self.waiting = 0
        self.next()
        return False

    def close(self):
        if self.watch:
            GLib.source_remove(self.watch)
        if self.waiting:
            GLib.source_remove(self.waiting)
        if self.sock:
            self.sock.close()
        self.sock, self.path, self.watch, self.waiting, self.pending = None, None, 0, 0, []
        self.attempt += 1               # an attempt still running no longer counts

    def disconnect(self):
        self.close()
        self.app.disconnected()


class Battery(Gtk.DrawingArea):
    """A small battery: filled to the charge, with a bolt while charging."""

    def __init__(self, percent, charging):
        super().__init__(content_width=34, content_height=18, valign=Gtk.Align.CENTER)
        self.percent, self.charging = percent, charging
        self.set_draw_func(self.draw)

    @staticmethod
    def rounded(cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -1.5708, 0)
        cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
        cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
        cr.arc(x + r, y + r, r, 3.1416, 4.7124)
        cr.close_path()

    def draw(self, _area, cr, width, height):
        body = width - 4                        # the rest is the pole
        cr.set_source_rgb(0.62, 0.62, 0.66)
        cr.set_line_width(1.6)
        self.rounded(cr, 0.8, 0.8, body - 1.6, height - 1.6, 4.5)
        cr.stroke()
        self.rounded(cr, body + 0.5, height / 2 - 3, 3, 6, 1.2)
        cr.fill()
        red, green, blue = ((0.20, 0.77, 0.42) if self.percent > 30 else
                            (1.0, 0.62, 0.18) if self.percent > 15 else (1.0, 0.36, 0.36))
        cr.set_source_rgb(red, green, blue)
        inner = body - 7
        self.rounded(cr, 3.5, 3.5, max(3, inner * min(100, self.percent) / 100), height - 7, 2.2)
        cr.fill()
        if self.charging:
            cr.set_source_rgb(1, 1, 1)
            x, y = body / 2, height / 2
            for dx, dy in ((1.5, -6.5), (-4, 1), (-0.5, 1), (-1.5, 6.5), (4, -1), (0.5, -1)):
                cr.line_to(x + dx, y + dy)
            cr.close_path()
            cr.fill_preserve()
            cr.set_source_rgb(0, 0, 0)
            cr.set_line_width(0.8)
            cr.stroke()


class Remote(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.speaker, self.reader = Speaker(), Reader()
        self.link = None
        self.alias = ""         # the speaker's name as the phone knows it
        self.auto = True        # connect without asking; off after "Disconnect"
        self.busy = False       # True while the widgets are set from the speaker's state
        self.poll = 0
        self.shown = ""         # the speaker state the page shows
        self.filter = (0, 0)    # DJ filter switched on here (filter, level): not readable
        self.hold = 0           # no redraw before this time: a finger is on a slider
        self.redraw = 0
        self.wanted = None      # (address, name) of the speaker chosen last
        self.session = None     # the session bus: the players on this phone
        self.local = {}         # their bus name -> "Playing", "Paused", "Stopped"
        self.recent = ""        # the one that played last
        self.looking = 0

    # ---- window

    def do_activate(self):
        if self.props.active_window:
            self.props.active_window.present()
            return
        css = Gtk.CssProvider()
        css.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win = Gtk.ApplicationWindow(application=self, title="PartyBox Remote",
                                    default_width=360, default_height=720)
        self.page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=14,
                            margin_bottom=28, margin_start=12, margin_end=12)
        self.box = self.page    # where add() puts things: the page or the open card
        win.set_child(Gtk.ScrolledWindow(child=self.page,
                                         hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.message = ""
        try:
            self.session = Gio.bus_get_sync(Gio.BusType.SESSION)
            for iface, member in (("org.freedesktop.DBus.Properties", "PropertiesChanged"),
                                  ("org.freedesktop.DBus", "NameOwnerChanged")):
                self.session.signal_subscribe(
                    None, iface, member, None, MPRIS if member == "NameOwnerChanged" else None,
                    Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE if member == "NameOwnerChanged"
                    else Gio.DBusSignalFlags.NONE, self.on_player)
        except GLib.Error:
            self.session = None
        self.look()
        self.link = DemoLink(self) if "--demo" in sys.argv else Classic(self)
        self.show_search()
        self.link.start()
        win.connect("close-request", self.on_close)
        win.present()

    def on_close(self, _win):
        if isinstance(self.link, Classic):
            self.link.close()
        return False

    # ---- players on this phone (MPRIS)
    #
    # Play, pause, next and previous go to them directly. Through the speaker they
    # would come back as Bluetooth media keys, which BlueZ hands to the player that
    # registered first: with two players open, often the wrong one.

    def on_player(self, _bus, _sender, path, _iface, member, _params):
        if member == "NameOwnerChanged" or path == "/org/mpris/MediaPlayer2":
            if not self.looking:
                self.looking = GLib.timeout_add(150, self.look)

    def look(self):
        """Read which players there are and what they do."""
        self.looking = 0
        found = {}
        if self.session:
            try:
                names = self.session.call_sync(
                    "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                    "ListNames", None, None, Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
            except GLib.Error:
                names = []
            for name in names:
                if not name.startswith(MPRIS + "."):
                    continue
                try:
                    found[name] = self.session.call_sync(
                        name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties",
                        "Get", GLib.Variant("(ss)", (MPRIS + ".Player", "PlaybackStatus")),
                        None, Gio.DBusCallFlags.NONE, 400, None).unpack()[0]
                except GLib.Error:
                    pass                # a player that does not answer is left alone
        for name, status in found.items():
            if status == "Playing":
                self.recent = name
        if found != self.local:
            self.local = found
            if self.link and self.link.path:
                self.show_remote()
        return False

    def local_player(self, key):
        """The player on this phone that a key is for, or None."""
        playing = [n for n, status in self.local.items() if status == "Playing"]
        if key == PLAY:
            if playing:
                return None
            paused = [n for n, status in self.local.items() if status == "Paused"]
            return self.recent if self.recent in paused else paused[0] if paused else None
        return self.recent if self.recent in playing else playing[0] if playing else None

    def state(self):
        return repr(vars(self.speaker)) + repr(self.local)

    def clear(self):
        while child := self.page.get_first_child():
            self.page.remove(child)
        self.box = self.page

    def card(self, title=None):
        """Start a new rounded panel; what is added next goes into it."""
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.box.add_css_class("card")
        self.page.append(self.box)
        if title:
            self.add(self.label(title, "head"))
        return self.box

    def add(self, widget):
        self.box.append(widget)
        return widget

    def label(self, string, style=None, wrap=True):
        lab = Gtk.Label(label=string, xalign=0, wrap=wrap)
        if style:
            lab.add_css_class(style)
        return lab

    def button(self, string, action, *args, icon=None, style=None, on=False):
        but = Gtk.Button(icon_name=icon) if icon else Gtk.Button(label=string)
        but.set_hexpand(True)
        if icon:
            but.set_tooltip_text(string)
        for cls in (style or "").split() + (["on"] if on else []):
            but.add_css_class(cls)
        but.connect("clicked", lambda _b: action(*args))
        return but

    def grid(self, buttons, columns):
        grid = Gtk.Grid(row_spacing=8, column_spacing=8, column_homogeneous=True)
        for i, but in enumerate(buttons):
            grid.attach(but, i % columns, i // columns, 1, 1)
        return self.add(grid)

    def slider(self, low, high, value, action, *args, vertical=False):
        """A slider for a finger. action(*args, value) runs shortly after it moved."""
        scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, low, high, 1)
        scale.set_value(value)
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        if vertical:
            scale.set_inverted(True)            # up is more
            scale.set_size_request(-1, 190)
            scale.set_halign(Gtk.Align.CENTER)
        timer = [0]

        def later():
            timer[0] = 0
            if self.link.path:
                action(*args, int(scale.get_value()))
            return False

        def moved(_scale):
            if self.busy:
                return
            self.hold = GLib.get_monotonic_time() + 1200000
            if timer[0]:
                GLib.source_remove(timer[0])
            timer[0] = GLib.timeout_add(120, later)
        scale.connect("value-changed", moved)
        return scale

    def slider_row(self, name, low, high, value, shown, action, *args):
        """name, slider, value. shown(value) is the text of the value."""
        row = Gtk.Box(spacing=10)
        row.append(Gtk.Label(label=name, xalign=0, width_chars=9))
        number = Gtk.Label(label=shown(value), width_chars=3, xalign=1)
        number.add_css_class("number")
        scale = self.slider(low, high, value, action, *args)
        scale.connect("value-changed", lambda s: number.set_label(shown(int(s.get_value()))))
        row.append(scale)
        row.append(number)
        return self.add(row)

    def say(self, message):
        self.message = message
        if not (self.link and self.link.path):
            self.show_search()

    # ---- search page

    def show_search(self):
        self.clear()
        self.add(self.label("PartyBox Remote", "title"))
        self.card()
        self.status = self.add(self.label(self.message or "Paired speakers", "dim"))
        self.found = self.add(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8))
        self.add(self.label("The speaker must be paired and switched on, as for music "
                            "(Settings, Bluetooth).", "dim"))
        self.grid([self.button("Look again", self.list_speakers)], 1)
        if isinstance(self.link, Classic):
            self.card()
            self.add(self.label("If connecting hangs: make the Bluetooth link to the speaker "
                                "anew. Music stops for a few seconds.", "dim"))
            self.grid([self.button("Reconnect Bluetooth", self.relink)], 1)
        self.list_speakers()

    def list_speakers(self):
        if not isinstance(self.link, Classic) or self.link.path:
            return
        try:
            with open(LAST) as f:
                last = f.read().strip()
        except OSError:
            last = ""

        def got(speakers):
            if self.link.path or not self.found.get_root():
                return
            while child := self.found.get_first_child():
                self.found.remove(child)
            for address, name, _address in speakers:
                self.found.append(self.button(name, self.choose, address, name, style="on"))
            if not speakers:
                self.status.set_label(self.message or "No paired PartyBox found")
            # the speaker used last, or the only one
            for address, name, _address in speakers:
                if self.auto and (address == last or len(speakers) == 1):
                    self.choose(address, name)
                    break
        self.link.speakers(got)

    def choose(self, address, name):
        if self.link.path:              # already connecting
            return
        self.message, self.alias, self.auto = "", name, False
        self.wanted = (address, name)
        self.status.set_label(f"Connecting to {name} ...")
        self.link.connect(address)

    def relink(self):
        """New Bluetooth link to the speaker chosen last (or the only one), then connect."""
        def go(speakers):
            wanted = self.wanted or (speakers[0][:2] if len(speakers) == 1 else None)
            if not wanted:
                self.status.set_label("Choose a speaker first")
                return
            self.status.set_label(f"Reconnecting Bluetooth to {wanted[1]} ...")
            self.link.relink(wanted[0], lambda: self.choose(*wanted) and False)
        self.link.speakers(go)

    # ---- link

    def connected(self, path):
        self.speaker, self.reader, self.message = Speaker(), Reader(), ""
        self.filter = (0, 0)
        self.shown = ""
        if path != "demo":
            os.makedirs(os.path.dirname(LAST), exist_ok=True)
            with open(LAST, "w") as f:
                f.write(path + "\n")
        self.show_remote()
        self.ask()
        self.poll = GLib.timeout_add_seconds(30, self.ask)

    def disconnected(self):
        if self.poll:
            GLib.source_remove(self.poll)
            self.poll = 0
        self.message = self.message or "Disconnected"
        self.show_search()

    def ask(self):
        for request in HELLO:
            self.send(request)
        return True

    def send(self, data):
        if self.link.path:
            self.link.send(data)

    def received(self, data):
        log("<", data)
        changed = False
        for command, body in self.reader.feed(data):
            changed |= self.speaker.take(command, body)
        # redraw only when a value differs: a redraw would empty the name field
        if changed and self.link.path and self.state() != self.shown:
            self.show_remote()
        return False

    def keep(self):
        """The page already shows the speaker's state as it is now: no redraw for it."""
        self.shown = self.state()

    # ---- remote page

    def show_remote(self):
        if not self.link.path:
            return False
        # not under a finger: sliders would lose their grip
        wait = self.hold - GLib.get_monotonic_time()
        if wait > 0:
            if not self.redraw:
                self.redraw = GLib.timeout_add(wait // 1000 + 50, self.show_later)
            return False
        s = self.speaker
        self.shown = self.state()
        self.busy = True
        self.clear()

        self.card().add_css_class("hero")
        top = Gtk.Box(spacing=10)
        name = self.label(s.name or self.alias or "PartyBox", "title")
        name.set_hexpand(True)
        top.append(name)
        if s.battery is not None and not s.mains_only:
            top.append(Battery(s.battery, s.charging))
            percent = Gtk.Label(label=f"{s.battery} %")
            percent.add_css_class("number")
            top.append(percent)
        self.add(top)
        facts = [s.model or "", f"firmware {s.firmware}" if s.firmware else "",
                 "on mains" if s.mains_only else "charging" if s.charging else ""]
        self.add(self.label(" · ".join(f for f in facts if f), "dim"))

        if s.status is not None or s.volume is not None:
            self.card("Music")
            if s.song or s.artist:
                self.add(self.label(" – ".join(x for x in (s.artist, s.song) if x)))
            # what plays on this phone counts before what the speaker heard about it
            playing = "Playing" in self.local.values() if self.local else s.status == PLAY
            keys = Gtk.Box(spacing=14, halign=Gtk.Align.CENTER)
            for but in (
                self.button("Previous", self.player, 0x41, PREVIOUS, style="round",
                            icon="media-skip-backward-symbolic"),
                self.button("Pause" if playing else "Play", self.player, 0x41,
                            PAUSE if playing else PLAY, style="round play on",
                            icon=f"media-playback-{'pause' if playing else 'start'}-symbolic"),
                self.button("Next", self.player, 0x41, NEXT, style="round",
                            icon="media-skip-forward-symbolic"),
                self.button("Mute", self.player, 0x43, 0 if s.mute else 1, on=bool(s.mute),
                            style="round", icon="audio-volume-muted-symbolic")):
                but.set_hexpand(False)
                but.set_valign(Gtk.Align.CENTER)
                keys.append(but)
            self.add(keys)
        if s.volume is not None:
            self.slider_row("Volume", 0, VOLUME_MAX, s.volume, str, self.set_volume)

        if s.bass is not None:
            self.card("Bass boost")
            self.grid([self.button(name, self.set_bass, value, on=s.bass == value)
                       for value, name in ((0, "Off"), (1, "1"), (2, "2"))], 3)

        presets = EQ_MODELS.get(s.pid)
        own = bool(s.eq_levels) and (s.eq_own == OWN_FIVE or bool(presets and OWN_SEVEN in presets))
        if s.eq is not None and (presets or own):
            self.card("Equalizer")
            buttons = [self.button(EQ_NAMES[e], self.eq_preset, e, presets[e], on=s.eq == e,
                                   style="chip")
                       for e in EQ_NAMES if presets and e in presets]
            if own:
                buttons.append(self.button("Own", self.eq_band, None, None, style="chip",
                                           on=s.eq == s.eq_own))
            self.grid(buttons, len(buttons) if len(buttons) < 5 else 3)
            if own:
                # lowest band left, highest right; known frequencies only
                bands = presets.get(OWN_SEVEN) if presets and s.eq_own == OWN_SEVEN else None
                sliders = Gtk.Box(spacing=0, homogeneous=True)
                sliders.add_css_class("eq")
                if s.eq != s.eq_own:
                    sliders.add_css_class("idle")       # a preset is on: moving a slider leaves it
                for n, level in enumerate(s.eq_levels):
                    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                    number = Gtk.Label(label=f"{level:+d}" if level else "0")
                    number.add_css_class("number")
                    scale = self.slider(-s.eq_scope, s.eq_scope, level, self.eq_band, n,
                                        vertical=True)
                    scale.add_mark(0, Gtk.PositionType.RIGHT, None)
                    scale.connect("value-changed", lambda sc, lab=number: lab.set_label(
                        f"{int(sc.get_value()):+d}" if int(sc.get_value()) else "0"))
                    column.append(number)
                    column.append(scale)
                    if bands:
                        hertz = bands[n][1]
                        foot = Gtk.Label(label=f"{hertz // 1000}k" if hertz >= 1000 else str(hertz))
                        foot.add_css_class("dim")
                        column.append(foot)
                    sliders.append(column)
                self.add(sliders)
                if not bands:
                    ends = Gtk.Box()
                    low, high = self.label("low", "dim"), self.label("high", "dim")
                    low.set_hexpand(True)
                    ends.append(low)
                    ends.append(high)
                    self.add(ends)

        if s.mic_bass is not None:
            self.card("Karaoke")
            if s.mic is not None:
                state = "Microphone connected" if s.mic > 0 else "No microphone connected"
                for n, (percent, charging) in sorted(s.mic_batteries.items()):
                    state += f" · microphone {n}: {percent} %" + (", charging" if charging else "")
                self.add(self.label(state, "dim"))
            if s.refused == SET_KARAOKE:
                self.add(self.label("The speaker refused the change. Is a microphone connected?"))
            top = mic_steps(s.pid, s.firmware)
            middle = top // 2

            def signed(value):
                return f"{value:+d}" if value else "0"
            self.slider_row("Mic bass", -middle, top - middle, s.mic_bass - middle, signed,
                            self.karaoke, MIC_BASS, middle)
            self.slider_row("Mic treble", -middle, top - middle, s.mic_treble - middle, signed,
                            self.karaoke, MIC_TREBLE, middle)
            self.slider_row("Echo", 0, top, s.mic_echo, str, self.karaoke, MIC_ECHO, 0)
            if s.tone_shift is not None:
                self.slider_row("Tone shift", -5, 5, s.tone_shift, signed, self.shift_tone)
            if s.vocal_removal is not None:
                self.grid([self.button("Vocal removal on" if s.vocal_removal else "Vocal removal off",
                                       self.set_info, VOCAL_REMOVAL, 0 if s.vocal_removal else 1,
                                       on=s.vocal_removal)], 1)

        if s.pattern is not None:
            self.card("Lights")
            if s.lights is not None:
                self.grid([self.button("Lights on" if s.lights else "Lights off",
                                       self.light, 0x99, 1, 0 if s.lights else 1, on=s.lights)], 1)
            patterns = s.patterns or list(PATTERNS)
            off = [] if s.lights is not None else [self.button("Off", self.light, 0x31, 1, 0,
                                                               on=s.pattern == 0, style="chip")]
            self.grid(off + [self.button(PATTERNS[p], self.light, 0x31, 1, p, on=s.pattern == p,
                                         style="chip")
                             for p in patterns], 3)
            swatches = [self.button("Loop", self.light, 0x36, 1, 0, on=bool(s.colour_loop),
                                    style="chip")]
            for colour in COLOURS:
                rgb = tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
                but = self.button("", self.light, 0x36, 1, 1, 0x32, 3, *rgb, style="swatch")
                dot = Gtk.DrawingArea(content_width=30, content_height=30)
                dot.set_draw_func(self.draw_dot, rgb, s.colour == rgb and not s.colour_loop)
                but.set_child(dot)
                swatches.append(but)
            self.grid(swatches, 5)
            if s.elements:
                self.grid([self.button(ELEMENTS[t][1], self.light, ELEMENTS[t][0], 1,
                                       0 if on else 1, on=on, style="chip")
                           for t, on in sorted(s.elements.items())], 3)

        self.card("Sounds")
        self.grid([self.button(name, self.send, frame(DJ_TONE, (tone,)), style="chip")
                   for tone, name in SOUNDS.items()], 3)

        self.card("Voices")
        self.grid([self.button(name, self.send, frame(DJ_VOICE, (voice,)), style="chip")
                   for voice, name in VOICES.items()], 3)

        self.card("Filters")
        self.add(self.label("A filter stays on until Off.", "dim"))
        for kind, name in FILTERS.items():
            row = Gtk.Box(spacing=0)
            row.append(Gtk.Label(label=name, xalign=0, width_chars=9))
            level = self.filter[1] if self.filter[0] == kind else 0
            steps = Gtk.Box(spacing=0, hexpand=True, homogeneous=True)
            steps.add_css_class("linked")
            steps.append(self.button("Off", self.set_filter, kind, 0))
            for n in range(1, FILTER_MAX + 1):
                steps.append(self.button(str(n), self.set_filter, kind, n, on=level == n))
            row.append(steps)
            self.add(row)

        self.card("Speaker")
        if s.feedback is not None:
            self.grid([self.button("Button sounds on" if s.feedback else "Button sounds off",
                                   self.set_feedback, 0 if s.feedback else 1, on=s.feedback)], 1)
        entry = Gtk.Entry(text=s.name or self.alias, max_length=24, hexpand=True)
        row = Gtk.Box(spacing=8)
        row.append(entry)
        rename = self.button("Rename", lambda: self.rename(entry.get_text()))
        rename.set_hexpand(False)
        row.append(rename)
        self.add(row)
        if s.serial:
            self.add(self.label(f"Serial number {s.serial}", "dim"))
        self.power_off = self.button("Power off", self.on_power, style="danger")
        self.grid([self.button("Disconnect", self.link.disconnect), self.power_off], 2)
        self.busy = False
        return False

    def show_later(self):
        self.redraw = 0
        if self.state() != self.shown:
            self.show_remote()
        return False

    @staticmethod
    def draw_dot(_area, cr, width, height, rgb, chosen):
        cr.set_source_rgb(*(c / 255 for c in rgb))
        cr.arc(width / 2, height / 2, min(width, height) / 2 - (0 if chosen else 5), 0, 6.2832)
        cr.fill()

    # ---- actions: send, and ask the speaker what it did

    def player(self, token, value):
        name = self.local_player(value) if token == 0x41 else None
        if name:
            method = {PLAY: "Play", PAUSE: "Pause", NEXT: "Next", PREVIOUS: "Previous"}[value]
            self.recent = name
            self.session.call(name, "/org/mpris/MediaPlayer2", MPRIS + ".Player", method, None,
                              None, Gio.DBusCallFlags.NONE, 2000, None, None)
            return
        self.send(set_player(token, value))
        self.send(frame(REQ_PLAYER))

    def set_volume(self, value):
        self.speaker.volume = value
        self.keep()
        self.send(set_player(0x42, value))

    def set_bass(self, value):
        self.send(frame(SET_BASS, (value,)))
        self.send(frame(REQ_BASS))

    def eq_preset(self, setting, bands):
        self.send(set_eq_preset(setting, bands))
        self.send(frame(REQ_EQ))

    def eq_band(self, band, level):
        """Switch to the own setting; with a band, set its level too."""
        s = self.speaker
        levels = list(s.eq_levels)
        if band is not None:
            levels[band] = level
            if s.eq == s.eq_own:        # the page stays as it is, only the slider moved
                s.eq_levels = levels
                self.keep()
        bands = (EQ_MODELS.get(s.pid) or {}).get(OWN_SEVEN)
        self.send(set_eq_own(s.eq_own, levels, s.eq_scope, bands))
        self.send(frame(REQ_EQ))

    def set_filter(self, kind, level):
        """One filter at a time: the one before is switched off first."""
        if self.filter[1] and self.filter[0] != kind:
            self.send(frame(DJ_FILTER, (self.filter[0], 0)))
        self.send(frame(DJ_FILTER, (kind, level)))
        self.filter = (kind, level)
        self.show_remote()

    def karaoke(self, kind, zero, value):
        # no keep(): if the speaker refuses, its answer puts the slider back
        self.speaker.refused = None
        self.send(frame(SET_KARAOKE, (kind, value + zero)))
        self.send(frame(REQ_KARAOKE))

    def shift_tone(self, value):
        self.set_info(TONE_SHIFT, value & 255)

    def set_info(self, token, value):
        self.send(frame(SET_INFO, (0, token, 1, value)))
        self.send(frame(REQ_INFO))

    def light(self, *body):
        self.send(set_light(*body))
        self.send(frame(REQ_LIGHT))

    def set_feedback(self, value):
        self.send(frame(SET_TONE, (value,)))
        self.send(frame(REQ_TONE))

    def rename(self, name):
        name = name.strip()
        if name and name != (self.speaker.name or self.alias):
            self.send(set_name(name))
            self.send(frame(REQ_INFO))
            self.alias = name       # this speaker does not report its name
            self.shown = ""
            self.show_remote()

    def on_power(self):
        """Second tap within 4 s switches the speaker off."""
        if self.power_off.get_label() == "Sure?":
            self.send(frame(POWER, (4,)))
        else:
            but = self.power_off
            but.set_label("Sure?")
            GLib.timeout_add_seconds(4, lambda: but.set_label("Power off") and False)


if __name__ == "__main__":
    Remote().run([sys.argv[0]])
