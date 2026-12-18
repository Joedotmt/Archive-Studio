import sys


if __name__ == "__main__":
    # Velopack's install/update hooks must run before Qt or any workers start.
    # Child processes also use this executable and must bypass those hooks.
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        if sys.argv[1:2] == ["--download-update"]:
            from jvvv.updates import download_update

            raise SystemExit(download_update())
        if sys.argv[1:2] not in (["--sample-video"], ["--catalogue-location-probe"]):
            import velopack

            velopack.App().set_auto_apply_on_startup(False).run()

    if sys.argv[1:2] == ["--sample-video"]:
        from jvvv.sampled_preview import main

        raise SystemExit(main(sys.argv[2:]))
    else:
        from jvvv.app import main

        raise SystemExit(main())
