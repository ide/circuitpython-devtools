from __future__ import annotations

import os
from pathlib import Path
import pwd
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
DEPLOY_SCRIPT = REPO_ROOT / "bin" / "deploy"
REPL_SCRIPT = REPO_ROOT / "bin" / "repl"


class DeployTests(unittest.TestCase):
    def test_sync_copies_deletes_and_preserves_device_files(self) -> None:
        for shell_name, shell_prefix in shell_invocations():
            with self.subTest(shell=shell_name), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp).resolve()
                # Include spaces in directory names to verify quoting across git, rsync, and circup
                project = create_project(tmp_path / "parent project", code="print('aaaa')\n")
                init_git_repo(project)
                (project / "src" / "helpers").mkdir()
                (project / "src" / "helpers" / "util.py").write_text(
                    "VALUE = 42\n", encoding="utf-8"
                )
                nested_devtools = project / "circuitpython-devtools" / "bin"
                nested_devtools.mkdir(parents=True)
                nested_deploy = nested_devtools / "deploy"
                shutil.copy2(DEPLOY_SCRIPT, nested_deploy)

                device = create_device(tmp_path / "CIRCUITPY 1")
                (device / "stale.py").write_text("old", encoding="utf-8")
                (device / "._code.py").write_text("appledouble", encoding="utf-8")
                (device / ".metadata_never_index").write_text("", encoding="utf-8")
                (device / "boot_out.txt").write_text("Adafruit CircuitPython", encoding="utf-8")
                (device / "log.txt").write_text("boot log", encoding="utf-8")
                (device / "settings.toml").write_text('WIFI_SSID = "device"\n', encoding="utf-8")

                env = make_clean_env(extra={"CIRCUITPY_DEVICE_PATH": str(device)})

                # Run from project root without src/settings.toml
                result = run_script(
                    nested_deploy,
                    [],
                    shell_prefix=shell_prefix,
                    cwd=project,
                    env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    (device / "code.py").read_text(encoding="utf-8"),
                    "print('aaaa')\n",
                )
                self.assertEqual(
                    (device / "helpers" / "util.py").read_text(encoding="utf-8"),
                    "VALUE = 42\n",
                )
                self.assertFalse((device / "stale.py").exists())
                self.assertFalse((device / "._code.py").exists())
                self.assertTrue((device / ".metadata_never_index").exists())
                self.assertEqual(
                    (device / "boot_out.txt").read_text(encoding="utf-8"),
                    "Adafruit CircuitPython",
                )
                self.assertEqual(
                    (device / "lib" / "existing.mpy").read_text(encoding="utf-8"),
                    "mpy-bytes",
                )
                self.assertEqual(
                    (device / "log.txt").read_text(encoding="utf-8"),
                    "boot log",
                )
                self.assertEqual(
                    (device / "settings.toml").read_text(encoding="utf-8"),
                    'WIFI_SSID = "device"\n',
                )

                # Add src/settings.toml and make a same-length edit to code.py to verify --checksum
                (project / "src" / "settings.toml").write_text(
                    'WIFI_SSID = "repo"\n', encoding="utf-8"
                )
                (project / "src" / "code.py").write_text("print('bbbb')\n", encoding="utf-8")
                result = run_script(
                    nested_deploy,
                    [],
                    shell_prefix=shell_prefix,
                    cwd=project / "src",
                    env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    (device / "settings.toml").read_text(encoding="utf-8"),
                    'WIFI_SSID = "repo"\n',
                )
                self.assertEqual(
                    (device / "code.py").read_text(encoding="utf-8"),
                    "print('bbbb')\n",
                )

    def test_project_directory_resolution_precedence_and_submodule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()

            devtools_origin = tmp_path / "devtools-origin"
            devtools_origin.mkdir()
            init_git_repo(devtools_origin)
            (devtools_origin / "bin").mkdir()
            shutil.copy2(DEPLOY_SCRIPT, devtools_origin / "bin" / "deploy")
            run_git(devtools_origin, ["add", "bin/deploy"])
            run_git(
                devtools_origin,
                [
                    "-c",
                    "user.email=test@example.com",
                    "-c",
                    "user.name=Test User",
                    "commit",
                    "-q",
                    "-m",
                    "Add deploy",
                ],
            )

            parent_repo = create_project(tmp_path / "parent-repo", code="print('parent')\n")
            init_git_repo(parent_repo)
            run_git(
                parent_repo,
                [
                    "-c",
                    "protocol.file.allow=always",
                    "submodule",
                    "add",
                    "-q",
                    str(devtools_origin),
                    "circuitpython-devtools",
                ],
            )
            submodule_dir = parent_repo / "circuitpython-devtools"
            submodule_deploy = submodule_dir / "bin" / "deploy"

            plain_project = create_project(tmp_path / "plain-project", code="print('plain')\n")
            env_project = create_project(tmp_path / "env-project", code="print('env')\n")
            flag_project = create_project(tmp_path / "flag-project", code="print('flag')\n")
            device = create_device(tmp_path / "CIRCUITPY")

            for shell_name, shell_prefix in shell_invocations():
                with self.subTest(shell=shell_name):
                    base_env = make_clean_env(extra={"CIRCUITPY_DEVICE_PATH": str(device)})

                    # Running inside the Git submodule resolves the enclosing parent repository
                    result = run_script(
                        submodule_deploy,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=submodule_dir,
                        env=base_env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        (device / "code.py").read_text(encoding="utf-8"),
                        "print('parent')\n",
                    )

                    # Running outside any Git repository falls back to $PWD
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=plain_project,
                        env=base_env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        (device / "code.py").read_text(encoding="utf-8"),
                        "print('plain')\n",
                    )

                    # CIRCUITPY_PROJECT_DIR overrides Git root and $PWD
                    env_override = make_clean_env(
                        extra={
                            "CIRCUITPY_DEVICE_PATH": str(device),
                            "CIRCUITPY_PROJECT_DIR": str(env_project),
                        }
                    )
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=parent_repo,
                        env=env_override,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        (device / "code.py").read_text(encoding="utf-8"),
                        "print('env')\n",
                    )

                    # -p, --project-dir, and --project-dir= override CIRCUITPY_PROJECT_DIR
                    for flag_args in (
                        ["-p", f"{flag_project}/"],
                        ["--project-dir", str(flag_project)],
                        [f"--project-dir={flag_project}"],
                    ):
                        (device / "code.py").write_text("reset\n", encoding="utf-8")
                        result = run_script(
                            DEPLOY_SCRIPT,
                            flag_args,
                            shell_prefix=shell_prefix,
                            cwd=parent_repo,
                            env=env_override,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(
                            (device / "code.py").read_text(encoding="utf-8"),
                            "print('flag')\n",
                        )

    def test_device_path_resolution_and_auto_detection(self) -> None:
        for shell_name, shell_prefix in shell_invocations():
            with self.subTest(shell=shell_name), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp).resolve()
                project = create_project(tmp_path / "project", code="print('mounted')\n")
                env_device = create_device(tmp_path / "env-device")
                flag_device = create_device(tmp_path / "flag-device")

                # --device-path and --device-path= override CIRCUITPY_DEVICE_PATH
                env_with_device = make_clean_env(
                    extra={"CIRCUITPY_DEVICE_PATH": str(env_device)}
                )
                for flag_args in (
                    ["--device-path", f"{flag_device}/"],
                    [f"--device-path={flag_device}"],
                ):
                    if (flag_device / "code.py").exists():
                        (flag_device / "code.py").unlink()
                    result = run_script(
                        DEPLOY_SCRIPT,
                        flag_args,
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=env_with_device,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((flag_device / "code.py").exists())
                    self.assertFalse((env_device / "code.py").exists())

                missing_device = tmp_path / "does-not-exist"
                result = run_script(
                    DEPLOY_SCRIPT,
                    ["--device-path", str(missing_device)],
                    shell_prefix=shell_prefix,
                    cwd=project,
                    env=make_clean_env(),
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(str(missing_device), result.stderr)

                # Exercise OS mount auto-detection under a temp root to avoid touching real drives
                mount_root = tmp_path / "mount-root"
                mount_root.mkdir()
                auto_env = make_clean_env(extra={"CIRCUITPY_MOUNT_ROOT": f"{mount_root}///"})

                result = run_script(
                    DEPLOY_SCRIPT,
                    [],
                    shell_prefix=shell_prefix,
                    cwd=project,
                    env=auto_env,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn("CIRCUITPY", result.stderr)

                if sys.platform == "darwin":
                    auto_mount = create_device(mount_root / "Volumes" / "CIRCUITPY")
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=auto_env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((auto_mount / "code.py").exists())
                elif sys.platform.startswith("linux"):
                    user = os.environ.get("USER") or pwd.getpwuid(os.getuid()).pw_name
                    run_media_mount = create_device(
                        mount_root / "run" / "media" / user / "CIRCUITPY"
                    )
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=auto_env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((run_media_mount / "code.py").exists())

                    media_mount = create_device(mount_root / "media" / user / "CIRCUITPY")
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=auto_env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((media_mount / "code.py").exists())

    def test_dry_run_makes_no_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            project = create_project(tmp_path / "project")
            (project / "requirements.txt").write_text("adafruit_minimqtt\n", encoding="utf-8")
            device = create_device(tmp_path / "CIRCUITPY", with_lib=False)
            (device / "stale.py").write_text("keep during dry run", encoding="utf-8")

            shim_dir = tmp_path / "shims"
            circup_log = tmp_path / "circup.log"
            write_argv_shim(shim_dir, "circup", circup_log)
            env = make_clean_env(
                path_prefix=shim_dir,
                extra={"CIRCUITPY_DEVICE_PATH": str(device)},
            )

            for shell_name, shell_prefix in shell_invocations():
                with self.subTest(shell=shell_name):
                    for dry_flag in ("-n", "--dry-run"):
                        result = run_script(
                            DEPLOY_SCRIPT,
                            ["-d", dry_flag],
                            shell_prefix=shell_prefix,
                            cwd=project,
                            env=env,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertTrue((device / "stale.py").exists())
                        self.assertFalse((device / "code.py").exists())
                        self.assertEqual(read_shim_calls(circup_log), [])
                        self.assertIn("Dry run:", result.stdout)

    def test_dependency_installation_with_circup_shim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            no_circup_bin = make_restricted_bin(tmp_path)
            shim_dir = tmp_path / "shims"
            circup_log = tmp_path / "circup.log"
            write_argv_shim(shim_dir, "circup", circup_log)

            for shell_name, shell_prefix in shell_invocations():
                with self.subTest(shell=shell_name):
                    case_dir = tmp_path / shell_name.replace("/", "_")
                    project = create_project(case_dir / "project")
                    requirements_file = project / "requirements.txt"
                    requirements_file.write_text("adafruit_minimqtt\n", encoding="utf-8")
                    device = create_device(case_dir / "CIRCUITPY", with_lib=True)

                    # Populated lib/ without -d succeeds even when circup is not installed
                    env_no_circup = make_clean_env(
                        path_override=str(no_circup_bin),
                        extra={"CIRCUITPY_DEVICE_PATH": str(device)},
                    )
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=env_no_circup,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)

                    # Requesting -d without circup points to the circup repository, not rshell
                    result = run_script(
                        DEPLOY_SCRIPT,
                        ["-d"],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=env_no_circup,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("circup repository", result.stderr)
                    self.assertNotIn("rshell", result.stderr)

                    env_with_shim = make_clean_env(
                        path_prefix=shim_dir,
                        extra={"CIRCUITPY_DEVICE_PATH": str(device)},
                    )
                    for dep_flag in ("-d", "--install-dependencies"):
                        if circup_log.exists():
                            circup_log.unlink()
                        result = run_script(
                            DEPLOY_SCRIPT,
                            [dep_flag],
                            shell_prefix=shell_prefix,
                            cwd=project,
                            env=env_with_shim,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(
                            read_shim_calls(circup_log),
                            [
                                [
                                    "--path",
                                    str(device),
                                    "install",
                                    "--requirement",
                                    str(requirements_file),
                                ]
                            ],
                        )

                    # Empty lib/ with requirements.txt auto-installs dependencies
                    empty_lib_device = create_device(
                        case_dir / "CIRCUITPY-empty-lib", with_lib=False
                    )
                    (empty_lib_device / "lib").mkdir()
                    circup_log.unlink()
                    env_empty_lib = make_clean_env(
                        path_prefix=shim_dir,
                        extra={"CIRCUITPY_DEVICE_PATH": str(empty_lib_device)},
                    )
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=env_empty_lib,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        read_shim_calls(circup_log),
                        [
                            [
                                "--path",
                                str(empty_lib_device),
                                "install",
                                "--requirement",
                                str(requirements_file),
                            ]
                        ],
                    )

                    # Without requirements.txt, skip auto-install but fail when -d is explicit
                    requirements_file.unlink()
                    circup_log.unlink()
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=env_empty_lib,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(read_shim_calls(circup_log), [])

                    result = run_script(
                        DEPLOY_SCRIPT,
                        ["-d"],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=env_empty_lib,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("requirements.txt", result.stderr)

    def test_error_handling_and_help(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            project = create_project(tmp_path / "project")
            device = create_device(tmp_path / "CIRCUITPY")
            no_rsync_bin = make_restricted_bin(tmp_path, omit={"rsync"})
            env_no_rsync = make_clean_env(
                path_override=str(no_rsync_bin),
                extra={"CIRCUITPY_DEVICE_PATH": str(device)},
            )
            env = make_clean_env(extra={"CIRCUITPY_DEVICE_PATH": str(device)})

            for shell_name, shell_prefix in shell_invocations():
                with self.subTest(shell=shell_name):
                    for help_flag in ("-h", "--help"):
                        result = run_script(
                            DEPLOY_SCRIPT,
                            [help_flag],
                            shell_prefix=shell_prefix,
                            cwd=project,
                            env=env_no_rsync,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn("Usage:", result.stdout)
                        self.assertIn("--project-dir", result.stdout)

                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=project,
                        env=env_no_rsync,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("rsync is not installed", result.stderr)

                    for bad_args in (
                        ["--unknown"],
                        ["-x"],
                        ["unexpected-positional"],
                        ["--", "unexpected-positional"],
                        ["-p"],
                        ["--project-dir"],
                        ["--project-dir="],
                        ["--device-path"],
                        ["--device-path="],
                    ):
                        result = run_script(
                            DEPLOY_SCRIPT,
                            bad_args,
                            shell_prefix=shell_prefix,
                            cwd=project,
                            env=env,
                        )
                        self.assertEqual(
                            result.returncode, 2, f"args={bad_args} stderr={result.stderr}"
                        )
                        self.assertIn("Usage:", result.stderr)

                    # Running inside standalone circuitpython-devtools (no src/) fails clearly
                    result = run_script(
                        DEPLOY_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=REPO_ROOT,
                        env=env,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("src", result.stderr)
                    self.assertIn("--project-dir", result.stderr)


class ReplTests(unittest.TestCase):
    def test_device_selection_and_baud_rate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            shim_dir = tmp_path / "shims"
            screen_log = tmp_path / "screen.log"
            write_argv_shim(shim_dir, "screen", screen_log)

            cli_device = tmp_path / "cli-device"
            env_device = tmp_path / "env-device"
            cli_device.write_text("", encoding="utf-8")
            env_device.write_text("", encoding="utf-8")

            env_override = make_clean_env(
                path_prefix=shim_dir,
                extra={"CIRCUITPY_SERIAL_DEVICE": str(env_device)},
            )
            env_custom = make_clean_env(
                path_prefix=shim_dir,
                extra={
                    "CIRCUITPY_SERIAL_DEVICE": str(env_device),
                    "CIRCUITPY_BAUD_RATE": "9600",
                },
            )

            for shell_name, shell_prefix in shell_invocations():
                with self.subTest(shell=shell_name):
                    if screen_log.exists():
                        screen_log.unlink()
                    result = run_script(
                        REPL_SCRIPT,
                        [str(cli_device)],
                        shell_prefix=shell_prefix,
                        cwd=tmp_path,
                        env=env_override,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        read_shim_calls(screen_log),
                        [["-D", "-R", "-S", "circuitpython", str(cli_device), "115200"]],
                    )

                    screen_log.unlink()
                    result = run_script(
                        REPL_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=tmp_path,
                        env=env_custom,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        read_shim_calls(screen_log),
                        [["-D", "-R", "-S", "circuitpython", str(env_device), "9600"]],
                    )

    def test_device_auto_detection_zero_one_two_devices(self) -> None:
        prefix = expected_serial_prefix()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            shim_dir = tmp_path / "shims"
            screen_log = tmp_path / "screen.log"
            write_argv_shim(shim_dir, "screen", screen_log)

            for shell_name, shell_prefix in shell_invocations():
                with self.subTest(shell=shell_name):
                    if screen_log.exists():
                        screen_log.unlink()
                    fake_dev = tmp_path / f"dev-{shell_name.replace('/', '_')}"
                    fake_dev.mkdir()
                    # Create unrelated serial files that must not match CircuitPython's glob
                    (fake_dev / "tty.Bluetooth-Incoming-Port").write_text("", encoding="utf-8")
                    (fake_dev / "ttyS0").write_text("", encoding="utf-8")
                    (fake_dev / "ttyUSB0").write_text("", encoding="utf-8")

                    env = make_clean_env(
                        path_prefix=shim_dir,
                        extra={"CIRCUITPY_DEV_DIR": str(fake_dev)},
                    )

                    # Zero matching devices
                    result = run_script(
                        REPL_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=tmp_path,
                        env=env,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(prefix, result.stderr)
                    self.assertEqual(read_shim_calls(screen_log), [])

                    # One matching device
                    first_device = fake_dev / f"{prefix}1101"
                    first_device.write_text("", encoding="utf-8")
                    result = run_script(
                        REPL_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=tmp_path,
                        env=env,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        read_shim_calls(screen_log),
                        [["-D", "-R", "-S", "circuitpython", str(first_device), "115200"]],
                    )

                    # Multiple matching devices
                    screen_log.unlink()
                    second_device = fake_dev / f"{prefix}1201"
                    second_device.write_text("", encoding="utf-8")
                    result = run_script(
                        REPL_SCRIPT,
                        [],
                        shell_prefix=shell_prefix,
                        cwd=tmp_path,
                        env=env,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(str(first_device), result.stderr)
                    self.assertIn(str(second_device), result.stderr)
                    self.assertIn("CIRCUITPY_SERIAL_DEVICE", result.stderr)
                    self.assertEqual(read_shim_calls(screen_log), [])

    def test_error_handling_and_help(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            no_screen_bin = make_restricted_bin(tmp_path, omit={"screen"})
            env_no_screen = make_clean_env(path_override=str(no_screen_bin))
            dummy_device = tmp_path / "device"
            dummy_device.write_text("", encoding="utf-8")
            missing_device = tmp_path / "missing-tty"

            shim_dir = tmp_path / "shims"
            write_argv_shim(shim_dir, "screen", tmp_path / "screen.log")
            env_with_shim = make_clean_env(path_prefix=shim_dir)

            for shell_name, shell_prefix in shell_invocations():
                with self.subTest(shell=shell_name):
                    for help_flag in ("-h", "--help"):
                        result = run_script(
                            REPL_SCRIPT,
                            [help_flag],
                            shell_prefix=shell_prefix,
                            cwd=tmp_path,
                            env=env_no_screen,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn("Usage:", result.stdout)
                        self.assertIn("CIRCUITPY_SERIAL_DEVICE", result.stdout)

                    result = run_script(
                        REPL_SCRIPT,
                        [str(dummy_device)],
                        shell_prefix=shell_prefix,
                        cwd=tmp_path,
                        env=env_no_screen,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("screen is not installed", result.stderr)

                    for bad_args in (
                        ["--unknown"],
                        ["-x"],
                        [""],
                        [str(dummy_device), "extra"],
                    ):
                        result = run_script(
                            REPL_SCRIPT,
                            bad_args,
                            shell_prefix=shell_prefix,
                            cwd=tmp_path,
                            env=env_with_shim,
                        )
                        self.assertEqual(
                            result.returncode, 2, f"args={bad_args} stderr={result.stderr}"
                        )
                        self.assertIn("Usage:", result.stderr)

                    for bad_baud in ("abc", "0", "0115200", "-115200"):
                        result = run_script(
                            REPL_SCRIPT,
                            [str(dummy_device)],
                            shell_prefix=shell_prefix,
                            cwd=tmp_path,
                            env=make_clean_env(
                                path_prefix=shim_dir,
                                extra={"CIRCUITPY_BAUD_RATE": bad_baud},
                            ),
                        )
                        self.assertEqual(
                            result.returncode, 2, f"baud={bad_baud} stderr={result.stderr}"
                        )
                        self.assertIn("CIRCUITPY_BAUD_RATE", result.stderr)

                    result = run_script(
                        REPL_SCRIPT,
                        [str(missing_device)],
                        shell_prefix=shell_prefix,
                        cwd=tmp_path,
                        env=env_with_shim,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(str(missing_device), result.stderr)


def shell_invocations() -> list[tuple[str, list[str]]]:
    return [
        ("direct", []),
        ("/bin/bash", ["/bin/bash"]),
    ]


def expected_serial_prefix() -> str:
    if sys.platform == "darwin":
        return "tty.usbmodem"
    if sys.platform.startswith("linux"):
        return "ttyACM"
    raise unittest.SkipTest(f"Unsupported test platform: {sys.platform}")


def run_script(
    script: Path,
    args: list[str],
    *,
    shell_prefix: list[str],
    cwd: Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*shell_prefix, str(script), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def run_git(directory: Path, args: list[str]) -> None:
    subprocess.run(
        ["git", *args],
        cwd=directory,
        check=True,
        capture_output=True,
        text=True,
    )


def init_git_repo(directory: Path) -> None:
    run_git(directory, ["init", "-q"])


def make_clean_env(
    *,
    path_prefix: Path | None = None,
    path_override: str | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("CIRCUITPY_")
    }
    if path_override is not None:
        env["PATH"] = path_override
    elif path_prefix is not None:
        env["PATH"] = f"{path_prefix}{os.pathsep}{env.get('PATH', '')}"
    if extra:
        env.update(extra)
    return env


def make_restricted_bin(directory: Path, *, omit: set[str] | None = None) -> Path:
    """Create a PATH directory containing only selected system utilities."""
    omit_set = omit or set()
    bin_directory = directory / "restricted-bin"
    bin_directory.mkdir(parents=True, exist_ok=True)
    for tool in ("bash", "dirname", "env", "git", "id", "ls", "rsync", "screen"):
        if tool in omit_set:
            continue
        resolved = shutil.which(tool)
        if resolved is not None:
            target = bin_directory / tool
            if not target.exists():
                target.symlink_to(resolved)
    return bin_directory


def write_argv_shim(directory: Path, name: str, log_file: Path) -> Path:
    """Create a shell shim that logs each call's argc and argv as NUL-delimited tokens."""
    directory.mkdir(parents=True, exist_ok=True)
    shim_path = directory / name
    quoted_log = shlex.quote(str(log_file))
    shim_path.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\000' \"$#\" >> {quoted_log}\n"
        'if [ "$#" -gt 0 ]; then\n'
        f"  printf '%s\\000' \"$@\" >> {quoted_log}\n"
        "fi\n",
        encoding="utf-8",
    )
    shim_path.chmod(shim_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return shim_path


def read_shim_calls(log_file: Path) -> list[list[str]]:
    if not log_file.exists():
        return []
    tokens = log_file.read_bytes().split(b"\0")
    calls: list[list[str]] = []
    index = 0
    while index < len(tokens) - 1:
        count = int(tokens[index])
        index += 1
        calls.append([token.decode("utf-8") for token in tokens[index : index + count]])
        index += count
    return calls


def create_project(directory: Path, *, code: str = "print('hello')\n") -> Path:
    src_directory = directory / "src"
    src_directory.mkdir(parents=True, exist_ok=True)
    (src_directory / "code.py").write_text(code, encoding="utf-8")
    return directory


def create_device(directory: Path, *, with_lib: bool = True) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if with_lib:
        lib_directory = directory / "lib"
        lib_directory.mkdir(exist_ok=True)
        (lib_directory / "existing.mpy").write_text("mpy-bytes", encoding="utf-8")
    return directory


if __name__ == "__main__":
    unittest.main()
