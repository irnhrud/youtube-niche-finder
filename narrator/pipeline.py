"""speak: plan -> synthesize -> persist per block; assemble: blocks -> one WAV."""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import NarratorError, audio, engines, manifest, narration_dir, profiles
from .engines import EngineUnavailable, SynthesisError
from .script import BREAK_PARAGRAPH, BREAK_SECTION, BREAK_SENTENCE, parse_script

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INTERRUPTED = 130

DEFAULT_PAUSES = {BREAK_SENTENCE: 0.15, BREAK_PARAGRAPH: 0.6, BREAK_SECTION: 1.2}
PREVIEW_CHARS = 60


@dataclass
class _Plan:
    entries: list                               # manifest block entries, in order
    synth: list                                 # indices to synthesize now, in order
    moves: list = field(default_factory=list)   # (old_file, new_file) for reused audio
    keep: set = field(default_factory=set)      # block files that stay in place
    reused: int = 0
    retake: set = field(default_factory=set)    # --redo blocks whose previous take is kept


def format_duration(seconds: float) -> str:
    seconds = float(seconds)
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes)} min {rest:04.1f} s"


def parse_block_list(spec: str, option: str) -> list:
    """'7' or '7,12-14' -> sorted unique block numbers."""
    numbers = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            raise NarratorError(f"{option}: empty item in '{spec}'; expected numbers and "
                                "ranges such as 7 or 7,12-14")
        first, dash, last = part.partition("-")
        try:
            lo = int(first)
            hi = int(last) if dash else lo
        except ValueError:
            raise NarratorError(f"{option}: '{part}' is not a block number or range; "
                                "expected for example 7 or 7,12-14") from None
        if lo < 1 or hi < lo:
            raise NarratorError(f"{option}: '{part}' is not a valid range; block numbers "
                                "start at 1 and a range must go upwards")
        numbers.update(range(lo, hi + 1))
    return sorted(numbers)


def _check_range(numbers, total: int, option: str) -> None:
    bad = [n for n in numbers if n < 1 or n > total]
    if bad:
        raise NarratorError(f"{option}: block {', '.join(map(str, bad))} is out of range; "
                            f"this script has blocks 1-{total}")


def read_script(path) -> str:
    path = Path(path)
    if not path.is_file():
        raise NarratorError(f"script file not found: {path}")
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise NarratorError(f"{path}: the script must be UTF-8 encoded text; "
                            "re-save it as UTF-8") from None
    except OSError as exc:
        raise NarratorError(f"{path}: cannot read script ({exc.strerror or exc})") from None


def default_out_dir(script_path) -> Path:
    return narration_dir() / Path(script_path).stem


def _same_script(recorded, script_path) -> bool:
    """True when the manifest was written for this very script file."""
    if not recorded:
        return False
    try:
        return Path(recorded).resolve() == Path(script_path).resolve()
    except OSError:
        return False


def _foreign_folder(out_dir: Path, old, script_path):
    """Why this output folder must not be touched for this script, or None.

    Returns (reason, adoptable): a manifest written for another script can be
    taken over with --adopt; block files without a manifest cannot.
    """
    if old is not None:
        recorded = (old.get("script") or {}).get("path")
        if _same_script(recorded, script_path):
            return None
        return (f"{out_dir} already holds the narration of another script: {recorded or 'unknown'} "
                f"(this script: {script_path}). Choose another folder with --out DIR; if the script "
                "file was only renamed or moved, add --adopt to continue in this folder", True)
    try:
        strays = sorted(item.name for item in out_dir.iterdir()
                        if manifest.BLOCK_FILE_RE.fullmatch(item.name))
    except OSError as exc:
        raise NarratorError(f"cannot read output folder {out_dir}: {exc}") from None
    if strays:
        return (f"{out_dir} has block audio of unknown origin ({strays[0]}"
                f"{' and others' if len(strays) > 1 else ''}) but no manifest.json; "
                "choose an empty or another folder with --out DIR", False)
    return None


def _duration_matches(path: Path, recorded) -> bool:
    """Guard against audio that is not what the manifest says (interrupted renames, swaps)."""
    if not isinstance(recorded, (int, float)):
        return False
    try:
        info = audio.wav_info(path)
    except audio.AudioError:
        return False
    return abs(info.duration_sec - recorded) <= 2.0 / max(info.sample_rate, 1)


def _reusable(old, out_dir: Path) -> dict:
    """hash -> list of old 'ok' entries whose audio is on disk and matches, in order."""
    pool = {}
    if not old:
        return pool
    for entry in old.get("blocks", []):
        if not isinstance(entry, dict) or entry.get("status") != manifest.STATUS_OK:
            continue
        name = entry.get("file")
        if not name or not manifest.BLOCK_FILE_RE.fullmatch(str(name)):
            continue
        if not (out_dir / name).is_file():
            continue
        if not _duration_matches(out_dir / name, entry.get("duration_sec")):
            continue
        pool.setdefault(entry.get("hash"), []).append(entry)
    return pool


def _plan(blocks, old, out_dir, sample_sha, fingerprint, selected, redo) -> _Plan:
    pool = _reusable(old, out_dir)
    plan = _Plan(entries=[], synth=[])
    for block in blocks:
        digest = manifest.block_hash(block.text, sample_sha, fingerprint)
        entry = {
            "index": block.index, "section": block.section, "text": block.text,
            "hash": digest, "break_after": block.break_after,
            "status": manifest.STATUS_PENDING, "file": None,
            "duration_sec": None, "error": None, "generated_at": None,
        }
        candidates = pool.get(digest) or []
        source = candidates.pop(0) if candidates else None
        if source is not None:
            new_name = manifest.block_filename(block.index)
            entry.update(status=manifest.STATUS_OK, file=new_name,
                         duration_sec=source.get("duration_sec"),
                         generated_at=source.get("generated_at"))
            if source["file"] == new_name:
                plan.keep.add(new_name)
            else:
                plan.moves.append((source["file"], new_name))
            if block.index in redo:
                # The previous take stays until the new one is safely written.
                plan.retake.add(block.index)
                plan.synth.append(block.index)
            else:
                plan.reused += 1
        elif block.index in selected:
            plan.synth.append(block.index)
        plan.entries.append(entry)
    return plan


def _print_blocks(blocks, plan) -> None:
    will = set(plan.synth)
    for block, entry in zip(blocks, plan.entries):
        if block.index in will:
            action = "synthesize"
        elif entry["status"] == manifest.STATUS_OK:
            action = "up to date"
        else:
            action = "not selected"
        preview = block.text if len(block.text) <= PREVIEW_CHARS else block.text[:PREVIEW_CHARS - 3] + "..."
        section = block.section if block.section is not None else "-"
        print(f"  {block.index:>3}  {action:<12}  {len(block.text):>4} chars  [{section}]  {preview}")


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise NarratorError(f"could not remove {path}: {exc}") from None


def _stage_file_plan(out_dir: Path, plan: _Plan) -> list:
    """Phase 1: move reused audio to temporary names, drop audio of removed blocks.

    Only files named block-NNN.wav (and this tool's temporary files) are touched.
    Returns the (temporary, final) pairs for _finish_file_plan. The new manifest
    is saved between the two phases: if the final renames are interrupted, the
    next run sees an 'ok' block without a file and narrates it again instead of
    trusting some other block's audio under an old name.
    """
    staged = []
    for old_name, new_name in plan.moves:
        tmp = out_dir / f".{new_name}.moving"
        os.replace(out_dir / old_name, tmp)
        staged.append((tmp, out_dir / new_name))
    in_flight = {tmp for tmp, _ in staged}
    for item in sorted(out_dir.iterdir()):
        name = item.name
        stale_block = manifest.BLOCK_FILE_RE.fullmatch(name) and name not in plan.keep
        stale_part = name.endswith(".wav.part") and manifest.BLOCK_FILE_RE.fullmatch(name[:-5])
        stale_move = (name.startswith(".") and name.endswith(".moving")
                      and manifest.BLOCK_FILE_RE.fullmatch(name[1:-7]) and item not in in_flight)
        if item.is_file() and (stale_block or stale_part or stale_move):
            _remove(item)
    return staged


def _finish_file_plan(staged: list) -> None:
    """Phase 2: temporary names -> final block names."""
    for tmp, final in staged:
        os.replace(tmp, final)


def speak(script_path, voice, out=None, engine_name=None, max_chars=None, first=None,
          only=None, redo=None, speak_headings=False, dry_run=False, adopt=False) -> int:
    """Narrate a script block by block. Returns the process exit code."""
    engine_name = engine_name or engines.DEFAULT_ENGINE

    # 1. Validate every input before loading the engine or writing anything.
    text = read_script(script_path)
    profile, sample_path = profiles.require_usable(voice)
    sample_sha = profile["sample"]["sha256"]
    engine_limit = engines.default_max_chars(engine_name)   # also rejects unknown engines
    limit = max_chars if max_chars is not None else engine_limit
    blocks = parse_script(text, limit, speak_headings)
    if not blocks:
        raise NarratorError(f"{script_path}: the script has no text to narrate "
                            "(only headings, markup or stage directions)")
    total = len(blocks)
    redo_set = set(parse_block_list(redo, "--redo")) if redo else set()
    _check_range(redo_set, total, "--redo")
    if only:
        selected = set(parse_block_list(only, "--only"))
        _check_range(selected, total, "--only")
    elif first is not None:
        if first < 1:
            raise NarratorError("--first must be a positive integer")
        if first > total:
            raise NarratorError(f"--first {first} is out of range; this script has blocks 1-{total}")
        selected = set(range(1, first + 1))
    else:
        selected = set(range(1, total + 1))
    selected |= redo_set

    out_dir = Path(out) if out else default_out_dir(script_path)
    if out_dir.exists() and not out_dir.is_dir():
        raise NarratorError(f"--out {out_dir} exists and is not a folder")
    old = manifest.load(out_dir) if out_dir.is_dir() else None

    # The folder must belong to this script before anything in it may change.
    foreign = _foreign_folder(out_dir, old, script_path) if out_dir.is_dir() else None
    if foreign is not None:
        reason, adoptable = foreign
        if adopt and adoptable:
            foreign = None                  # deliberate takeover; hash matching does the rest
        elif not dry_run:
            raise NarratorError(reason)
        else:
            old = None                      # a real run would be refused; plan from scratch

    # 2. Engine. A dry run never loads it: the fingerprint comes from the manifest
    #    when the same engine produced it, otherwise every block counts as new.
    engine = None
    if dry_run:
        old_engine = (old or {}).get("engine") or {}
        fingerprint = (old_engine.get("fingerprint")
                       if old_engine.get("name") == engine_name else None) or f"{engine_name}/?"
    else:
        engine = engines.create(engine_name)      # UnknownEngine / EngineUnavailable
        fingerprint = engine.fingerprint()

    plan = _plan(blocks, old, out_dir, sample_sha, fingerprint, selected, redo_set)

    if dry_run:
        print(f"Dry run: {total} blocks from {script_path} (max {limit} chars per block, "
              f"engine {engine_name}, voice {voice}); nothing is synthesized or written.")
        _print_blocks(blocks, plan)
        print(f"Would synthesize {len(plan.synth)} of {total} blocks; "
              f"{plan.reused} already up to date. Output folder: {out_dir}")
        if foreign is not None:
            print(f"warning: a real run would be refused: {foreign[0]}", file=sys.stderr)
        return EXIT_OK

    # 3. Let the engine prove it can start before the folder is changed in any way.
    warm_up = getattr(engine, "warm_up", None)
    if plan.synth and callable(warm_up):
        warm_up()                               # EngineUnavailable: nothing was written

    # 4. Persist the plan: temporary names, cleanup, manifest, final names.
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        staged = _stage_file_plan(out_dir, plan)
    except OSError as exc:
        raise NarratorError(f"cannot prepare output folder {out_dir}: {exc}") from None

    old_audio = (old or {}).get("audio") if (plan.reused or plan.retake) else None
    data = {
        "schema_version": manifest.SCHEMA_VERSION,
        "script": {"path": str(script_path), "name": Path(script_path).stem},
        "voice": {"name": profile.get("name", voice), "sample_sha256": sample_sha},
        "engine": {"name": engine_name, "fingerprint": fingerprint},
        "audio": old_audio or {"sample_rate": None, "channels": 1, "sample_width": 2},
        "options": {"max_chars": limit, "speak_headings": bool(speak_headings)},
        "updated_at": None,
        "blocks": plan.entries,
    }
    manifest.save(out_dir, data)
    try:
        _finish_file_plan(staged)
    except OSError as exc:
        raise NarratorError(f"cannot rename block audio in {out_dir}: {exc}. Run the same "
                            "command again; blocks left without audio are narrated anew") from None

    for old_name, new_name in plan.moves:
        print(f"  renamed  {old_name} -> {new_name}")

    # 5. Synthesize, saving audio and manifest after every block.
    by_index = {entry["index"]: entry for entry in plan.entries}
    done = 0
    interrupted = False
    fatal = None
    kept_takes = []                             # --redo blocks whose new take failed
    for index in plan.synth:
        entry = by_index[index]
        name = manifest.block_filename(index)
        part = out_dir / (name + ".part")
        retake = index in plan.retake
        try:
            result = engine.synthesize(entry["text"], sample_path)
            if not result.pcm or result.sample_rate <= 0:
                raise SynthesisError("the engine returned no audio")
            expected = data["audio"]["sample_rate"]
            if expected and expected != result.sample_rate:
                raise SynthesisError(f"the engine returned {result.sample_rate} Hz audio, but this "
                                     f"folder already holds {expected} Hz blocks")
        except KeyboardInterrupt:
            interrupted = True
            break
        except EngineUnavailable as exc:
            fatal = str(exc)
            break
        except Exception as exc:
            # SynthesisError is the engine contract; any other exception from an
            # engine fails this block the same way, so one bad block never takes
            # the finished ones down with a stack trace.
            message = " ".join(str(exc).split()) or type(exc).__name__
            if not isinstance(exc, SynthesisError) and str(exc).strip():
                message = f"{type(exc).__name__}: {message}"
            if retake:
                kept_takes.append(index)
                print(f"  failed   block {index}: {message} (redo failed; the previous take "
                      "is kept)", file=sys.stderr)
                continue
            entry.update(status=manifest.STATUS_FAILED, file=None, duration_sec=None,
                         error=message, generated_at=None)
            manifest.save(out_dir, data)
            print(f"  failed   block {index}: {message}", file=sys.stderr)
            continue
        # Writing: a disk problem is not a block problem, so it stops the run.
        frames = len(result.pcm) // 2
        try:
            audio.write_wav(part, result.pcm, result.sample_rate)
            os.replace(part, out_dir / name)
        except KeyboardInterrupt:
            _discard(part)
            interrupted = True
            break
        except OSError as exc:
            _discard(part)
            fatal = (f"cannot write {out_dir / name}: {exc.strerror or exc}; "
                     "the run was stopped (check free disk space and permissions)")
            break
        data["audio"]["sample_rate"] = result.sample_rate
        entry.update(status=manifest.STATUS_OK, file=name,
                     duration_sec=round(frames / result.sample_rate, 6),
                     error=None, generated_at=manifest.utc_now())
        manifest.save(out_dir, data)
        done += 1
        print(f"  ok       block {index} -> {name} ({format_duration(entry['duration_sec'])})")

    # 6. Summary.
    ok = [e for e in plan.entries if e["status"] == manifest.STATUS_OK]
    failed = [e["index"] for e in plan.entries if e["status"] == manifest.STATUS_FAILED]
    pending = [e["index"] for e in plan.entries if e["status"] == manifest.STATUS_PENDING]
    duration = sum(e["duration_sec"] or 0 for e in ok)
    if interrupted:
        print(f"Interrupted: {_count(done)} narrated in this run, {len(ok)} of {total} ready "
              f"in {out_dir}. Run the same command again to continue.", file=sys.stderr)
        return EXIT_INTERRUPTED
    if fatal is not None:
        raise NarratorError(f"{fatal}\n{len(ok)} of {total} blocks are ready in {out_dir}.")
    if done == 0 and not failed and not pending and not kept_takes:
        print(f"Everything is up to date: {total} blocks, {format_duration(duration)}, in {out_dir}")
    else:
        print(f"Narrated {_count(done)} ({plan.reused} reused); {len(ok)} of {total} ready, "
              f"total {format_duration(duration)}, in {out_dir}")
    if pending:
        print(f"Not narrated yet (pending): {_numbers(pending)}. "
              "Run without --first/--only to narrate the rest.")
    if kept_takes:
        print(f"Redo failed for blocks: {_numbers(kept_takes)}; their previous takes were kept. "
              "Run the same --redo again to retry.", file=sys.stderr)
    if failed:
        print(f"Failed blocks: {_numbers(failed)}. Run the same command again to retry them.",
              file=sys.stderr)
    return EXIT_ERROR if failed or kept_takes else EXIT_OK


def _discard(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _count(n: int) -> str:
    return f"{n} block" if n == 1 else f"{n} blocks"


def _numbers(indices) -> str:
    return ", ".join(str(i) for i in indices)


def resolve_narration_dir(target) -> Path:
    """assemble accepts the output folder or the script file it was made from."""
    path = Path(target)
    if path.is_dir():
        return path
    by_script = default_out_dir(path)
    if by_script.is_dir():
        return by_script
    if path.is_file():
        raise NarratorError(f"{path} has not been narrated yet (no {by_script}); run first: "
                            f"narrate.py speak {path} --voice NAME")
    raise NarratorError(f"{path}: no such narration folder or script; run "
                        "narrate.py speak SCRIPT --voice NAME first")


def assemble(target, partial=False, pauses=None, output=None) -> int:
    """Join the blocks of a narration into one mono WAV with pauses between them."""
    pause_sec = dict(DEFAULT_PAUSES)
    pause_sec.update({k: v for k, v in (pauses or {}).items() if v is not None})
    for kind, value in pause_sec.items():
        if value < 0:
            raise NarratorError(f"--pause-{kind} must not be negative")

    out_dir = resolve_narration_dir(target)
    data = manifest.load(out_dir)
    if data is None:
        raise NarratorError(f"{out_dir} has no manifest.json; narrate the script first: "
                            "narrate.py speak SCRIPT --voice NAME")
    entries = sorted((e for e in data["blocks"] if isinstance(e, dict)),
                     key=lambda e: e.get("index", 0))
    total = len(entries)
    ready = [e for e in entries if e.get("status") == manifest.STATUS_OK]
    not_ready = [e.get("index") for e in entries if e.get("status") != manifest.STATUS_OK]
    script_path = (data.get("script") or {}).get("path") or "SCRIPT"
    voice = (data.get("voice") or {}).get("name") or "NAME"
    rerun = f"narrate.py speak {script_path} --voice {voice}"
    if not_ready and not partial:
        raise NarratorError(f"blocks not narrated yet: {_numbers(not_ready)}. Finish with: {rerun} "
                            "(or pass --partial to join only the ready blocks)")
    if not ready:
        raise NarratorError(f"no narrated blocks in {out_dir}; run first: {rerun}")

    # Check that the audio on disk matches the manifest before writing anything.
    problems = []
    infos = {}
    for entry in ready:
        index = entry.get("index")
        name = entry.get("file") or ""
        path = out_dir / name
        if not name or not path.is_file():
            problems.append((index, "audio file is missing"))
            continue
        try:
            info = audio.wav_info(path)
        except audio.AudioError:
            problems.append((index, "audio file is unreadable"))
            continue
        if info.channels != 1 or info.sample_width != 2:
            problems.append((index, "audio is not mono 16-bit"))
            continue
        infos[index] = info
    rates = sorted({info.sample_rate for info in infos.values()})
    reference = (data.get("audio") or {}).get("sample_rate")
    if len(rates) > 1:
        if reference not in rates:
            reference = max(rates, key=lambda r: sum(1 for i in infos.values() if i.sample_rate == r))
        for index, info in infos.items():
            if info.sample_rate != reference:
                problems.append((index, f"sample rate {info.sample_rate} Hz differs from {reference} Hz"))
    if problems:
        problems.sort(key=lambda p: p[0] or 0)
        details = "; ".join(f"block {i}: {why}" for i, why in problems)
        redo = ",".join(str(i) for i, _ in problems)
        raise NarratorError(f"audio does not match the manifest ({details}). "
                            f"Regenerate with: {rerun} --redo {redo}")
    sample_rate = rates[0]

    name = (data.get("script") or {}).get("name") or out_dir.name
    out_path = Path(output) if output else out_dir / f"{name}.wav"
    if out_path.name == manifest.MANIFEST_FILE or manifest.BLOCK_FILE_RE.fullmatch(out_path.name):
        raise NarratorError(f"--output {out_path.name}: this name is reserved for the narration "
                            "folder's own files; choose another name ending in .wav")
    if out_path.suffix.lower() != ".wav":
        raise NarratorError(f"--output {out_path.name}: the assembled file must be a .wav file")

    parts = []
    for pos, entry in enumerate(ready):
        parts.append(audio.read_frames(out_dir / entry["file"]))
        if pos + 1 < len(ready):
            gap = pause_sec.get(entry.get("break_after"), pause_sec[BREAK_PARAGRAPH])
            parts.append(audio.silence(gap, sample_rate))
    pcm = audio.concat(parts)
    tmp = out_path.with_name(out_path.name + ".part")
    try:
        if out_path.parent != Path(""):
            out_path.parent.mkdir(parents=True, exist_ok=True)
        audio.write_wav(tmp, pcm, sample_rate)
        os.replace(tmp, out_path)
    except OSError as exc:
        _discard(tmp)
        raise NarratorError(f"could not write {out_path}: {exc}") from None

    if len(ready) < total:
        print(f"warning: assembled {len(ready)} of {total} blocks (partial preview); "
              f"missing blocks: {_numbers(not_ready)}", file=sys.stderr)
    print(f"Assembled {_count(len(ready))}: {out_path} ({format_duration(len(pcm) / 2 / sample_rate)})")
    return EXIT_OK
