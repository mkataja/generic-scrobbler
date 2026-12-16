#!/usr/bin/env python3

import argparse
from collections import OrderedDict
from datetime import datetime, timedelta
import re
import sys
import unicodedata

from pylast import LastFMNetwork, SessionKeyGenerator

import config


TRACK_LENGTH = 300
TIME_FORMAT = '%Y-%m-%d %H:%M:%S'
FEAT_REGEX = r"\s+((?:feat|ft)\.?\s+.*)"


def get_track_artist_string(artist):
    return re.sub(FEAT_REGEX, '', artist)


def get_track_title_string(artist, title, extra_info):
    if extra_info != '':
        title = "{} ({})".format(title, extra_info)

    feat = re.findall(FEAT_REGEX, artist)
    if len(feat) > 0:
        title = "{} ({})".format(title, feat[0])

    return title


def track_is_id(track):
    return track['artist'].lower() == 'id' or track['title'].lower().startswith('id')


class Scrobbler():
    def __init__(self):
        self.network = LastFMNetwork(api_key=config.API_KEY,
                                     api_secret=config.API_SECRET,
                                     username=config.USERNAME)

    def authenticate_interactively(self):
        key_gen = SessionKeyGenerator(self.network)
        auth_url = key_gen.get_web_auth_url()
        print("Please auth at: {}".format(auth_url))
        input("Press enter when done...")
        session_key = key_gen.get_web_auth_session_key(auth_url)
        print("Session key is: {} (update your config.py!)".format(session_key))
        return session_key

    def set_session_key(self, session_key):
        self.network.session_key = session_key

# Ordered from the most specific format to the most generic one. When several
# matchers parse the same number of lines, auto-detection picks the first.
regexes = OrderedDict([
    ("(01:18:52) 01. Artist - Track [Something] (Something)", r"^\([\d:]+\) \d+\. (.*?) - ([^[]*?)(?: \[([^]]*)\])?(?: \(.*?\))?$"),
    ("Traktor export", r".* \t(.*) \t(.*)()"),
    ("ABGT Youtube", r"\d+\.\s*(.*?)\s*[’‘'](.*?)[’‘']\s*(?:\[(.*?)\])?"),
    ("1001 Tracklists export", r"(?:\d+\.|\[(?:\d+:)*\d+\]) (.+?) - (.+?)(?: \((.+?)\))?( \[.*\])?$"),
    ("01. Artist - Track (Remix) [Label]", r"^\d+\.\s*(.*?)\s*-\s*([^([]+)(?:\s+\((.*?)\))?\s*(?:\[.*?\])?$"),
    ("[optional time or tracknum] Artist - Track", r"^(?:\d+\.|\d?\d:\d\d(?::\d\d)?)?\s*(.*?)\s+[-–]\s+(.*)()$"),
])


def parse(regex, lines):
    """Returns the (artist, title, extra info, ...) groups of each line the regex matches."""
    matches = (re.search(regex, line) for line in lines)
    return [match.groups(default='') for match in matches if match]


def detect_matcher(lines):
    """Returns the matcher that parses the most lines, or None if it can't parse most of them."""
    non_empty_lines = [line for line in lines if line.strip()]
    counts = OrderedDict((name, len(parse(regex, non_empty_lines)))
                         for name, regex in regexes.items())
    best_count = max(counts.values())
    if best_count * 2 <= len(non_empty_lines):
        return None
    return next(name for name, count in counts.items() if count == best_count)


def list_matchers(file=sys.stdout):
    for index, name in enumerate(regexes, start=1):
        print("{}. {}".format(index, name), file=file)


def pick_matcher():
    print("\nAvailable matchers:")
    list_matchers()
    return list(regexes)[int(input("Pick a matcher by number: ")) - 1]


def resolve_matcher(value):
    """Returns the matcher name for a 1-based matcher number or a matcher name, or None."""
    if value.isdigit() and 1 <= int(value) <= len(regexes):
        return list(regexes)[int(value) - 1]
    return value if value in regexes else None


def normalise(line):
    # NFKC turns styled letters such as 𝗦𝗧𝗘𝗥𝗘𝗢 or 𝙈𝙖𝙙 into plain ones, but keeps accents.
    return unicodedata.normalize('NFKC', line)


def read_tracklist_interactively():
    print("Enter tracklist. End with ^D (or ^Z in windows).")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        lines.append(normalise(line))
    return lines


def read_tracklist_file(path):
    if path == '-':
        text = sys.stdin.read()
    else:
        with open(path, encoding='utf-8') as f:
            text = f.read()
    return [normalise(line) for line in text.splitlines()]


def build_tracks(lines, matcher, start_time):
    """Returns the tracks to scrobble and the ID tracks to skip.

    A start_time of None means the last track ends now."""
    results = parse(regexes[matcher], lines)
    if start_time is None:
        start_time = datetime.utcnow() - timedelta(seconds=TRACK_LENGTH * len(results))

    tracks = [{'artist': get_track_artist_string(r[0].strip()),
               'title': get_track_title_string(r[0].strip(), r[1].strip(), r[2]),
               'timestamp': start_time + timedelta(seconds=TRACK_LENGTH * i)}
              for i, r in enumerate(results)]

    ids = [track for track in tracks if track_is_id(track)]
    tracks = [track for track in tracks if not track_is_id(track)]
    return tracks, ids


def print_tracks(tracks, ids):
    print("Found following tracks:")
    for track in tracks:
        print("[{}] {} - {}".format(track['timestamp'], track['artist'], track['title']))

    if len(ids) > 0:
        print("\nIgnoring {} ID tracks:".format(len(ids)))
        for track in ids:
            print("{} - {}".format(track['artist'], track['title']))

    print("\n{} tracks in total".format(len(tracks)))


def parse_args():
    parser = argparse.ArgumentParser(
        description="Scrobble a tracklist to Last.fm. Without options, it asks for "
                    "everything interactively. With --yes or --dry-run it never asks "
                    "anything, and fails instead when it would need to.")
    parser.add_argument('-f', '--file',
                        help="read the tracklist from this file, or from stdin with -")
    parser.add_argument('-m', '--matcher',
                        help="matcher number or name to use instead of detecting the format")
    parser.add_argument('--list-matchers', action='store_true',
                        help="list the matchers and exit")
    parser.add_argument('-s', '--start',
                        help="start time of the first track in UTC, as YYYY-MM-DD HH:MM:SS. "
                             "Without it, the last track ends now.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('-y', '--yes', action='store_true',
                      help="submit the tracks without asking")
    mode.add_argument('-n', '--dry-run', action='store_true',
                      help="print the parsed tracks without submitting them")
    args = parser.parse_args()

    args.interactive = not (args.yes or args.dry_run)
    if args.interactive and args.file == '-':
        parser.error("reading the tracklist from stdin needs --yes or --dry-run, "
                     "because the confirmation prompt can't read stdin after it")
    if args.matcher is not None:
        matcher = resolve_matcher(args.matcher)
        if matcher is None:
            parser.error("unknown matcher {!r}, see --list-matchers".format(args.matcher))
        args.matcher = matcher
    if args.start is not None:
        try:
            args.start = datetime.strptime(args.start, TIME_FORMAT)
        except ValueError:
            parser.error("--start must look like YYYY-MM-DD HH:MM:SS")
    return args


def main():
    args = parse_args()
    if args.list_matchers:
        list_matchers()
        return 0

    s = None
    if not args.dry_run:
        s = Scrobbler()
        if not config.SESSION_KEY and not args.interactive:
            print("SESSION_KEY is not set in config.py. Run once without --yes to "
                  "authenticate.", file=sys.stderr)
            return 1
        s.set_session_key(config.SESSION_KEY or s.authenticate_interactively())

    lines = read_tracklist_file(args.file) if args.file else read_tracklist_interactively()

    matcher = args.matcher
    if matcher is None:
        matcher = detect_matcher(lines)
        if matcher is not None:
            print("\nDetected format: {}".format(matcher))
        elif args.interactive:
            print("\nCould not detect the tracklist format.")
            matcher = pick_matcher()
        else:
            print("Could not detect the tracklist format. Pick one with --matcher:",
                  file=sys.stderr)
            list_matchers(file=sys.stderr)
            return 1

    start_time = args.start
    if start_time is None and args.interactive:
        format_example = datetime.strftime(datetime.utcnow(), TIME_FORMAT)
        time_input = input("Enter start time (e.g. {}) in UTC (or empty for end time now): "
                           .format(format_example))
        if time_input != "":
            start_time = datetime.strptime(time_input, TIME_FORMAT)

    while True:
        print("\nRegex is {}\n".format(regexes[matcher]))
        tracks, ids = build_tracks(lines, matcher, start_time)

        if len(tracks) == 0:
            print("No tracks found")
            if not args.interactive:
                return 1
            answer = input("\nInput m to pick another matcher, or anything else to quit: ")
        else:
            print_tracks(tracks, ids)
            if args.dry_run:
                return 0
            if args.yes:
                answer = 'y'
            else:
                answer = input("\nInput y to submit these tracks (check date!), "
                               "or m to pick another matcher: ")

        if answer == 'm':
            matcher = pick_matcher()
            continue

        if answer == 'y' and len(tracks) > 0:
            print("Submitting...")
            s.network.scrobble_many(tracks)
            print("Done")
        else:
            print("Cancelled")
        return 0


if __name__ == '__main__':
    sys.exit(main())
