"""The blind-test build's entry point: the ordinary one (app_main), after the
blind-test entries are put in place."""
import blind
import app_main

if __name__ == "__main__":
    blind.install()
    app_main.main()
