"""Command line interface: argparse, subcommands, exit codes, messages.

Exit codes: 0 success; 1 runtime error (including partially failed synthesis);
2 argument error (argparse); 130 interrupted.
"""

import argparse
import sys

from . import NarratorError, engines, pipeline, profiles

PURPOSE = ("Voice profiles are only for your own voice or a voice whose owner has given "
           "explicit consent. The tool ships no ready-made voices and takes samples only "
           "from local files you provide.")


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"'{value}' is not valid: the value must be a positive integer")
    return number


def _seconds(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        number = -1.0
    if not 0 <= number < float("inf"):
        raise argparse.ArgumentTypeError(f"'{value}' is not valid: expected seconds, 0 or more")
    return number


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="narrate.py",
        description="Narrate scripts locally in your own cloned voice: register a voice sample "
                    "once, turn a text/markdown script into per-block WAV files, join them "
                    "into one file. " + PURPOSE)
    sub = ap.add_subparsers(dest="command", metavar="{profile,speak,assemble}")

    # profile ------------------------------------------------------------
    profile = sub.add_parser("profile", help="create, list and remove voice profiles",
                             description="Manage voice profiles. " + PURPOSE)
    psub = profile.add_subparsers(dest="profile_command", metavar="{add,list,remove}")
    add = psub.add_parser(
        "add", help="create a voice profile from a local recording",
        description="Create a named voice profile from a local recording (wav, m4a or mp3; "
                    "m4a/mp3 need ffmpeg). " + PURPOSE + " Creating a profile requires "
                    "confirming this with --consent or at the interactive prompt; the "
                    "confirmation is stored in the profile.")
    add.add_argument("name", help="profile name: 1-40 characters from a-z, 0-9, '-' and '_'")
    add.add_argument("--sample", required=True, metavar="FILE",
                     help="local audio file with the voice: at least 10 s, 15-30 s recommended")
    add.add_argument("--consent", choices=profiles.CONSENT_TYPES,
                     help="'own': this is my own voice; 'permission': the owner of the voice "
                          "explicitly agreed (requires --voice-owner)")
    add.add_argument("--voice-owner", metavar="NAME",
                     help="whose voice this is, when --consent permission")
    add.add_argument("--replace", action="store_true", help="overwrite an existing profile")
    psub.add_parser("list", help="show saved voice profiles")
    remove = psub.add_parser("remove", help="delete a profile together with its voice sample")
    remove.add_argument("name")
    profile.set_defaults(profile_parser=profile)

    # speak --------------------------------------------------------------
    speak = sub.add_parser(
        "speak", help="narrate a script into per-block WAV files",
        description="Split a .txt/.md script into blocks and narrate each block into its own "
                    "WAV file, tracked in manifest.json. Running again narrates only the "
                    "blocks that changed. Markup and anything in [square brackets] is not spoken.")
    speak.add_argument("script", help="script file (.txt or .md, UTF-8)")
    speak.add_argument("--voice", metavar="NAME", help="voice profile to use (required)")
    speak.add_argument("--out", metavar="DIR",
                       help="output folder (default: data/narration/<script name>/); scripts "
                            "with the same file name need different folders")
    speak.add_argument("--engine", metavar="NAME", default=engines.DEFAULT_ENGINE,
                       help=f"synthesis engine: {', '.join(engines.available())} "
                            f"(default: {engines.DEFAULT_ENGINE}; 'stub' makes test tones "
                            "without the model)")
    speak.add_argument("--max-chars", type=_positive_int, metavar="N",
                       help="longest block in characters (default: the engine's limit)")
    trial = speak.add_mutually_exclusive_group()
    trial.add_argument("--first", type=_positive_int, metavar="N",
                       help="trial run: narrate only the first N blocks")
    trial.add_argument("--only", metavar="LIST",
                       help="trial run: narrate only these blocks, e.g. 5 or 2,5-6")
    speak.add_argument("--redo", metavar="LIST",
                       help="narrate these blocks again even if unchanged, e.g. 7 or 7,12-14 "
                            "(also outside --first/--only); if the new take fails, the "
                            "previous one is kept")
    speak.add_argument("--adopt", action="store_true",
                       help="continue in an output folder whose manifest was written for another "
                            "script file (use after renaming or moving the script); without it "
                            "such a folder is refused")
    speak.add_argument("--speak-headings", action="store_true",
                       help="narrate headings as blocks of their own (default: not spoken)")
    speak.add_argument("--dry-run", action="store_true",
                       help="show the blocks and what would be narrated; writes nothing")
    speak.set_defaults(speak_parser=speak)

    # assemble -----------------------------------------------------------
    assemble = sub.add_parser(
        "assemble", help="join narrated blocks into one WAV file",
        description="Join the blocks listed in manifest.json into one mono WAV with pauses "
                    "between sentences, paragraphs and sections. Needs neither ffmpeg nor the model.")
    assemble.add_argument("target", metavar="DIR_OR_SCRIPT",
                          help="narration folder, or the script it was made from")
    assemble.add_argument("--partial", action="store_true",
                          help="join only the blocks that are ready (for a preview)")
    defaults = pipeline.DEFAULT_PAUSES
    assemble.add_argument("--pause-sentence", type=_seconds, metavar="S",
                          help=f"pause after a sentence break (default {defaults['sentence']})")
    assemble.add_argument("--pause-paragraph", type=_seconds, metavar="S",
                          help=f"pause after a paragraph (default {defaults['paragraph']})")
    assemble.add_argument("--pause-section", type=_seconds, metavar="S",
                          help=f"pause after a section (default {defaults['section']})")
    assemble.add_argument("--output", metavar="FILE",
                          help="result file, must end in .wav and must not be manifest.json or "
                               "block-NNN.wav (default: <folder>/<script name>.wav)")
    return ap


def _cmd_profile(args) -> int:
    if args.profile_command == "add":
        data, warnings = profiles.add_profile(args.name, args.sample, args.consent,
                                              args.voice_owner, args.replace)
        if args.consent == "own" and args.voice_owner:
            print("note: --voice-owner is ignored with --consent own", file=sys.stderr)
        for warning in warnings:
            print(f"warning: {warning}", file=sys.stderr)
        sample = data["sample"]
        print(f"Profile '{data['name']}' saved: sample {sample['duration_sec']:.1f} s, "
              f"{sample['sample_rate']} Hz mono, consent: {data['consent']['type']}")
        return 0
    if args.profile_command == "list":
        found = profiles.list_profiles()
        if not found:
            print("No voice profiles yet. Create one from a recording of your own voice:\n"
                  "  python3 narrate.py profile add NAME --sample FILE --consent own")
            return 0
        print(f"{'NAME':<20} {'SAMPLE':>8}  {'CONSENT':<11} CREATED")
        for item in found:
            if item.get("broken"):
                print(f"{item['name']:<20} (unreadable profile.json)")
                continue
            sample = item.get("sample") or {}
            consent = item.get("consent") or {}
            kind = consent.get("type") or "missing"
            if consent.get("voice_owner"):
                kind += f" ({consent['voice_owner']})"
            duration = sample.get("duration_sec")
            shown = f"{duration:.1f} s" if isinstance(duration, (int, float)) else "?"
            created = str(item.get("created_at") or "?")[:10]
            print(f"{str(item.get('name', '?')):<20} {shown:>8}  {kind:<11} {created}")
        return 0
    if args.profile_command == "remove":
        profiles.remove_profile(args.name)
        print(f"Profile '{args.name}' and its voice sample were removed.")
        return 0
    args.profile_parser.print_help()
    return 2


def _cmd_speak(args) -> int:
    if not args.voice:
        args.speak_parser.error("a voice profile is required: --voice NAME "
                                "(see: narrate.py profile list)")
    return pipeline.speak(args.script, args.voice, out=args.out, engine_name=args.engine,
                          max_chars=args.max_chars, first=args.first, only=args.only,
                          redo=args.redo, speak_headings=args.speak_headings,
                          dry_run=args.dry_run, adopt=args.adopt)


def _cmd_assemble(args) -> int:
    pauses = {"sentence": args.pause_sentence, "paragraph": args.pause_paragraph,
              "section": args.pause_section}
    return pipeline.assemble(args.target, partial=args.partial, pauses=pauses, output=args.output)


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "profile":
            return _cmd_profile(args)
        if args.command == "speak":
            return _cmd_speak(args)
        if args.command == "assemble":
            return _cmd_assemble(args)
        parser.print_help()
        return 2
    except NarratorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
