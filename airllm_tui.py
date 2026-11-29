#!/usr/bin/env python3
"""Textual management UI for AirLLM.

Run with `airllm tui`, `airllm-installer tui` or `python airllm_tui.py`.
Long-running work (pip, downloads, inference) happens in Textual workers so the
interface stays responsive.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

try:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, VerticalScroll
    from textual.widgets import (
        Button,
        DataTable,
        Footer,
        Header,
        Input,
        RichLog,
        Static,
        TabbedContent,
        TabPane,
    )
except ImportError:  # pragma: no cover - the installer adds textual automatically
    print("Textual non installato. Esegui: airllm-installer install", file=sys.stderr)
    raise SystemExit(1)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import airllm_installer as installer  # noqa: E402
import airllm_models as models  # noqa: E402

CSS = """
Screen { background: #0f1117; }
TabbedContent { height: 1fr; }
ContentTab { padding: 0; }
TabPane { padding: 1 2; }
.panel { height: auto; padding: 1; border: round #3a4055; }
RichLog { height: 1fr; border: round #3a4055; background: #151823; }
DataTable { height: 1fr; border: round #3a4055; }
Button { min-width: 16; margin: 0 1; }
Input { width: 1fr; margin: 0 1; }
.field-label { width: 18; padding: 1 0; color: #8aa0c8; }
#dash-status, #server-status, #model-info { color: #c8d6f5; }
#chat-stream { height: 6; padding: 1; border: round #3a4055; }
Horizontal { height: auto; }
VerticalScroll { height: 1fr; }
"""


def env_value(key: str, default: str = "") -> str:
    return os.environ.get(key) or installer.load_config().get(key) or default


class AirLLMApp(App):
    TITLE = "AirLLM Manager"
    SUB_TITLE = "installer · models · API · chat"
    CSS = CSS
    BINDINGS = [
        Binding("f5", "refresh_all", "Refresh"),
        Binding("ctrl+c", "quit", "Quit", show=False),
    ]

    def __init__(self, initial_tab: str = "") -> None:
        super().__init__()
        self.initial_tab = initial_tab
        self.server_process: subprocess.Popen | None = None
        self.displayed_models: list[dict] = []
        self.selected_model: str | None = None
        self.pending_removal: str | None = None
        self.chat_history: list[dict] = []
        self.chat_text = ""

    # ---------------------------------------------------------------- UI
    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="tab-dashboard"):
            with TabPane("Dashboard", id="tab-dashboard"):
                yield Static("Caricamento...", id="dash-status", classes="panel")
                with Horizontal():
                    yield Button("Install / Repair", id="btn-install")
                    yield Button("Update", id="btn-update")
                    yield Button("Verify", id="btn-verify")
                    yield Button("Smoke test", id="btn-smoke")
                    yield Button("Doctor", id="btn-doctor")
                yield RichLog(id="dash-log", highlight=True, markup=True, max_lines=500)
            with TabPane("Models", id="tab-models"):
                with Horizontal():
                    yield Input(placeholder="Cerca modello (es. Qwen, Llama)...", id="model-search")
                    yield Button("Cerca", id="btn-model-search")
                    yield Button("Installa", id="btn-model-install")
                    yield Button("Rimuovi", id="btn-model-remove")
                    yield Button("Attiva", id="btn-model-activate")
                yield Static("Seleziona un modello dalla tabella.", id="model-info", classes="panel")
                yield DataTable(id="model-table", zebra_stripes=True, cursor_type="row")
            with TabPane("Chat", id="tab-chat"):
                with Horizontal():
                    yield Static("Modello", classes="field-label")
                    yield Input(value=env_value("AIRLLM_MODEL", "Qwen/Qwen3-0.6B"), id="chat-model")
                with Horizontal():
                    yield Static("Host", classes="field-label")
                    yield Input(value=env_value("AIRLLM_HOST", "127.0.0.1"), id="chat-host")
                    yield Static("Porta", classes="field-label")
                    yield Input(value=env_value("AIRLLM_PORT", "8000"), id="chat-port")
                yield Static("", id="chat-stream")
                yield RichLog(id="chat-log", markup=True, wrap=True, max_lines=500)
                with Horizontal():
                    yield Input(placeholder="Scrivi un messaggio e premi Invio...", id="chat-input")
                    yield Button("Invia", id="btn-send")
            with TabPane("Server", id="tab-server"):
                with Horizontal():
                    yield Static("Host", classes="field-label")
                    yield Input(value=env_value("AIRLLM_HOST", "127.0.0.1"), id="server-host")
                    yield Static("Porta", classes="field-label")
                    yield Input(value=env_value("AIRLLM_PORT", "8000"), id="server-port")
                with Horizontal():
                    yield Static("Modello", classes="field-label")
                    yield Input(value=env_value("AIRLLM_MODEL", "Qwen/Qwen3-0.6B"), id="server-model")
                yield Static("Server fermo", id="server-status", classes="panel")
                with Horizontal():
                    yield Button("Avvia", id="btn-server-start")
                    yield Button("Ferma", id="btn-server-stop")
                    yield Button("Stato", id="btn-server-status")
                    yield Button("Log server", id="btn-server-log")
                yield RichLog(id="server-log", highlight=True, markup=True, max_lines=500)
            with TabPane("Settings", id="tab-settings"):
                with VerticalScroll():
                    with Horizontal():
                        yield Static("Torch", classes="field-label")
                        yield Input(value=env_value("AIRLLM_TORCH", "auto"), id="set-torch")
                    with Horizontal():
                        yield Static("Versione", classes="field-label")
                        yield Input(value=env_value("AIRLLM_VERSION", "latest"), id="set-version")
                    with Horizontal():
                        yield Static("Extras", classes="field-label")
                        yield Input(value=env_value("AIRLLM_EXTRAS", ""), id="set-extras")
                    with Horizontal():
                        yield Static("HF token", classes="field-label")
                        yield Input(value=env_value("AIRLLM_HF_TOKEN", ""), id="set-hf-token", password=True)
                    with Horizontal():
                        yield Static("API key", classes="field-label")
                        yield Input(value=env_value("AIRLLM_API_KEY", ""), id="set-api-key", password=True)
                    with Horizontal():
                        yield Static("Max seq len", classes="field-label")
                        yield Input(value=env_value("AIRLLM_MAX_SEQ_LEN", "512"), id="set-seq-len")
                    with Horizontal():
                        yield Button("Salva .env", id="btn-save-env")
                        yield Button("Auto-update", id="btn-schedule")
                    with Horizontal():
                        yield Static("Digita UNINSTALL", classes="field-label")
                        yield Input(placeholder="UNINSTALL", id="uninstall-confirm")
                        yield Button("Disinstalla", id="btn-uninstall")
                    yield Static("", id="settings-info", classes="panel")
            with TabPane("Logs", id="tab-logs"):
                with Horizontal():
                    yield Button("Aggiorna log", id="btn-logs-refresh")
                yield RichLog(id="files-log", highlight=True, markup=True, max_lines=1000)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#model-table", DataTable)
        table.add_columns("ID", "Stato", "Dimensione", "Famiglia", "Sorgente")
        if self.initial_tab:
            tab_id = self.initial_tab if self.initial_tab.startswith("tab-") else "tab-" + self.initial_tab
            self.query_one(TabbedContent).active = tab_id
        self.action_refresh_all()
        self.set_interval(15, self.refresh_server_status)

    # ------------------------------------------------------------ helpers
    def emit(self, widget_id: str, text: str) -> None:
        """Write to a RichLog from any thread."""
        def write() -> None:
            try:
                self.query_one(f"#{widget_id}", RichLog).write(text.rstrip() or " ")
            except Exception:
                pass

        if threading_main():
            write()
        else:
            with contextlib.suppress(Exception):
                self.call_from_thread(write)

    def status(self, widget_id: str, text: str) -> None:
        def update() -> None:
            try:
                self.query_one(f"#{widget_id}", Static).update(text)
            except Exception:
                pass

        if threading_main():
            update()
        else:
            with contextlib.suppress(Exception):
                self.call_from_thread(update)

    def core(self, argv: list[str], log_id: str = "dash-log", after=None) -> None:
        """Run an installer command in a worker, streaming its output."""
        buffer = io.StringIO()

        def execute() -> None:
            self.emit(log_id, f"$ airllm-installer {' '.join(argv)}")
            try:
                with contextlib.redirect_stdout(buffer):
                    code = installer.dispatch(argv)
            except SystemExit as exc:
                code = int(exc.code or 0)
            except Exception as exc:
                buffer.write(f"ERRORE: {exc}\n")
                code = 1
            for line in buffer.getvalue().splitlines():
                self.emit(log_id, line)
            self.emit(log_id, f"[exit {code}]")
            if after:
                after()

        self.run_worker(execute, thread=True)

    # ---------------------------------------------------------- dashboard
    def refresh_dashboard(self) -> None:
        def execute() -> None:
            venv = Path(installer.option(argparse.Namespace(), "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
            version = installer.installed_version(venv) or "non installato"
            latest = installer.latest_version() or "n/a"
            state = installer.read_state().get("status", "n/a")
            self.status("dash-status", f"AirLLM: [b]{version}[/b]  ·  latest: {latest}  ·  stato: {state}  ·  venv: {venv}")
            self.emit("dash-log", f"Status aggiornato: {version} (latest {latest})")

        self.run_worker(execute, thread=True)

    # ------------------------------------------------------------- models
    def refresh_models(self, query: str = "") -> None:
        def execute() -> None:
            items = models.available_models(query, 20)
            self.call_from_thread(self.fill_table, items)

        self.run_worker(execute, thread=True)

    def fill_table(self, items: list[dict]) -> None:
        self.displayed_models = items
        self.pending_removal = None
        table = self.query_one("#model-table", DataTable)
        table.clear()
        for item in items:
            state = "pronto" if item.get("ready") else ("installato" if item.get("installed") else "disponibile")
            table.add_row(
                item["id"],
                state,
                item.get("size") or "-",
                item.get("family") or "-",
                item.get("source", ""),
                key=item["id"],
            )
        self.status("model-info", f"{len(items)} modelli · seleziona una riga per installare, attivare o rimuovere")

    def selected(self) -> dict | None:
        table = self.query_one("#model-table", DataTable)
        if 0 <= table.cursor_row < len(self.displayed_models):
            return self.displayed_models[table.cursor_row]
        return None

    def install_selected(self) -> None:
        item = self.selected()
        if not item:
            self.status("model-info", "Seleziona prima un modello nella tabella.")
            return
        model_id = item["id"]
        self.status("model-info", f"Installazione di {model_id} in corso...")

        def execute() -> None:
            try:
                models.install_model(model_id, on_log=lambda message: self.emit("dash-log", message))
                self.emit("dash-log", f"Modello pronto: {model_id}")
                self.refresh_models(self.query_one("#model-search", Input).value)
            except Exception as exc:
                self.emit("dash-log", f"ERRORE installazione {model_id}: {exc}")
                self.status("model-info", f"Errore: {exc}")

        self.run_worker(execute, thread=True)

    def remove_selected(self) -> None:
        item = self.selected()
        if not item:
            self.status("model-info", "Seleziona prima un modello nella tabella.")
            return
        model_id = item["id"]
        if self.pending_removal != model_id:
            self.pending_removal = model_id
            self.status("model-info", f"Conferma: clicca di nuovo 'Rimuovi' per eliminare {model_id}.")
            return
        self.pending_removal = None

        def execute() -> None:
            removed = models.remove_model(model_id, on_log=lambda message: self.emit("dash-log", message))
            self.emit("dash-log", f"Rimozione {model_id}: {'OK' if removed else 'non trovato'}")
            self.refresh_models(self.query_one("#model-search", Input).value)

        self.run_worker(execute, thread=True)

    def activate_selected(self) -> None:
        item = self.selected()
        if not item:
            self.status("model-info", "Seleziona prima un modello nella tabella.")
            return
        model_id = item["id"]
        self.query_one("#chat-model", Input).value = model_id
        self.query_one("#server-model", Input).value = model_id
        self.query_one(TabbedContent).active = "tab-server"
        self.status("server-status", f"Modello attivo: {model_id} (avvia il server per usarlo)")

    # --------------------------------------------------------------- chat
    def send_chat(self) -> None:
        field = self.query_one("#chat-input", Input)
        content = field.value.strip()
        if not content:
            return
        field.value = ""
        model_id = self.query_one("#chat-model", Input).value.strip() or "Qwen/Qwen3-0.6B"
        host = self.query_one("#chat-host", Input).value.strip() or "127.0.0.1"
        port = self.query_one("#chat-port", Input).value.strip() or "8000"
        api_key = env_value("AIRLLM_API_KEY")
        self.chat_history.append({"role": "user", "content": content})
        self.emit("chat-log", f"[bold cyan]Tu:[/bold cyan] {content}")
        self.chat_text = ""
        self.status("chat-stream", "In attesa del server...")

        def execute() -> None:
            import httpx

            url = f"http://{host}:{port}/v1/chat/completions"
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            payload = {
                "model": model_id,
                "messages": self.chat_history,
                "stream": True,
                "max_tokens": 512,
                "temperature": 0.7,
            }
            answer = ""
            try:
                with httpx.stream("POST", url, json=payload, headers=headers, timeout=None) as response:
                    if response.status_code >= 400:
                        raise RuntimeError(f"HTTP {response.status_code}: {response.read().decode(errors='replace')[:300]}")
                    for line in response.iter_lines():
                        if not line.startswith("data: "):
                            continue
                        data = line[6:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if "error" in chunk:
                            raise RuntimeError(chunk["error"].get("message", str(chunk["error"])))
                        delta = chunk.get("choices", [{}])[0].get("delta", {})
                        piece = delta.get("content") or ""
                        if piece:
                            answer += piece
                            self.chat_text = answer
                            self.status("chat-stream", answer)
            except Exception as exc:
                answer = f"[red]Errore: {exc}[/red]"
            self.chat_text = ""
            self.status("chat-stream", "")
            self.chat_history.append({"role": "assistant", "content": answer})
            self.emit("chat-log", f"[bold green]AirLLM:[/bold green] {answer}")

        self.run_worker(execute, thread=True)

    # ------------------------------------------------------------- server
    def server_url(self) -> str:
        host = self.query_one("#server-host", Input).value.strip() or "127.0.0.1"
        port = self.query_one("#server-port", Input).value.strip() or "8000"
        return f"http://{host}:{port}"

    def start_server(self) -> None:
        if self.server_process and self.server_process.poll() is None:
            self.status("server-status", "Il server è già in esecuzione.")
            return
        host = self.query_one("#server-host", Input).value.strip() or "127.0.0.1"
        port = self.query_one("#server-port", Input).value.strip() or "8000"
        model = self.query_one("#server-model", Input).value.strip()

        def execute() -> None:
            venv = Path(installer.option(argparse.Namespace(), "venv", "AIRLLM_VENV", str(HERE / "venv"))).expanduser().resolve()
            python = installer.venv_python(venv)
            if not python.exists():
                self.status("server-status", "Venv mancante: esegui prima l'installazione.")
                return
            log_path = HERE / "server.log"
            command = [str(python), str(HERE / "airllm_server.py"), "--host", host, "--port", port]
            if model:
                command += ["--model", model]
            env = dict(os.environ)
            token = self.query_one("#set-hf-token", Input).value.strip()
            api_key = self.query_one("#set-api-key", Input).value.strip()
            if token:
                env["AIRLLM_HF_TOKEN"] = token
            if api_key:
                env["AIRLLM_API_KEY"] = api_key
            try:
                handle = log_path.open("ab")
                self.server_process = subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT, env=env)
                self.emit("server-log", f"Avviato: {' '.join(command)} (pid {self.server_process.pid})")
                for _ in range(30):
                    time.sleep(0.5)
                    if self.server_health():
                        self.status("server-status", f"Server attivo: {self.server_url()}/v1")
                        self.read_server_log()
                        return
                self.status("server-status", "Avviato, ma /healthz non risponde ancora: controlla il log.")
            except Exception as exc:
                self.status("server-status", f"Errore avvio server: {exc}")

        self.run_worker(execute, thread=True)

    def stop_server(self) -> None:
        process = self.server_process
        if not process or process.poll() is not None:
            self.status("server-status", "Nessun server in esecuzione.")
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        self.server_process = None
        self.status("server-status", "Server fermato.")
        self.emit("server-log", "Server fermato.")

    def server_health(self) -> bool:
        import httpx

        try:
            response = httpx.get(self.server_url() + "/healthz", timeout=1.0)
            return response.status_code == 200
        except Exception:
            return False

    def refresh_server_status(self) -> None:
        def execute() -> None:
            if self.server_health():
                state = "attivo"
            elif self.server_process and self.server_process.poll() is None:
                state = "avvio in corso"
            else:
                state = "fermo"
            self.status("server-status", f"Server [b]{state}[/b] · {self.server_url()}/v1")

        self.run_worker(execute, thread=True)

    def read_server_log(self) -> None:
        def execute() -> None:
            path = HERE / "server.log"
            if not path.exists():
                self.emit("server-log", "Nessun log server trovato.")
                return
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
            for line in lines:
                self.emit("server-log", line)

        self.run_worker(execute, thread=True)

    # ----------------------------------------------------------- settings
    def save_env(self) -> None:
        updates = {
            "AIRLLM_TORCH": self.query_one("#set-torch", Input).value.strip(),
            "AIRLLM_VERSION": self.query_one("#set-version", Input).value.strip(),
            "AIRLLM_EXTRAS": self.query_one("#set-extras", Input).value.strip(),
            "AIRLLM_HF_TOKEN": self.query_one("#set-hf-token", Input).value.strip(),
            "AIRLLM_API_KEY": self.query_one("#set-api-key", Input).value.strip(),
            "AIRLLM_MAX_SEQ_LEN": self.query_one("#set-seq-len", Input).value.strip(),
            "AIRLLM_HOST": self.query_one("#server-host", Input).value.strip(),
            "AIRLLM_PORT": self.query_one("#server-port", Input).value.strip(),
            "AIRLLM_MODEL": self.query_one("#server-model", Input).value.strip(),
        }
        env_file = HERE / ".env"
        lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
        remaining = dict(updates)
        output = []
        for line in lines:
            if "=" in line and not line.lstrip().startswith("#"):
                key = line.split("=", 1)[0].strip()
                if key in remaining:
                    output.append(f"{key}={remaining.pop(key)}")
                    continue
            output.append(line)
        for key, value in remaining.items():
            output.append(f"{key}={value}")
        env_file.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
        self.status("settings-info", f"Salvato {env_file} (le nuove variabili valgono al prossimo avvio).")

    # -------------------------------------------------------------- events
    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        actions = {
            "btn-install": lambda: self.core(["install"]),
            "btn-update": lambda: self.core(["update"]),
            "btn-verify": lambda: self.core(["verify"]),
            "btn-smoke": lambda: self.core(["smoketest"]),
            "btn-doctor": lambda: self.core(["doctor"]),
            "btn-model-search": lambda: self.refresh_models(self.query_one("#model-search", Input).value.strip()),
            "btn-model-install": self.install_selected,
            "btn-model-remove": self.remove_selected,
            "btn-model-activate": self.activate_selected,
            "btn-send": self.send_chat,
            "btn-server-start": self.start_server,
            "btn-server-stop": self.stop_server,
            "btn-server-status": self.refresh_server_status,
            "btn-server-log": self.read_server_log,
            "btn-save-env": self.save_env,
            "btn-schedule": lambda: self.core(["schedule"], "settings-info"),
            "btn-uninstall": self.uninstall,
            "btn-logs-refresh": self.read_logs,
        }
        if button_id in actions:
            actions[button_id]()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "chat-input":
            self.send_chat()
        elif event.input.id == "model-search":
            self.refresh_models(event.value.strip())

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        item = self.selected()
        if item:
            self.selected_model = item["id"]
            state = "pronto" if item.get("ready") else ("installato" if item.get("installed") else "disponibile")
            self.status("model-info", f"[b]{item['id']}[/b] · {state} · {item.get('size') or 'dimensione sconosciuta'} · {item.get('family', '')}")

    def uninstall(self) -> None:
        value = self.query_one("#uninstall-confirm", Input).value.strip()
        if value != "UNINSTALL":
            self.status("settings-info", "Digita esattamente UNINSTALL per confermare la disinstallazione.")
            return
        self.core(["--yes", "uninstall"], "settings-info")

    def read_logs(self) -> None:
        def execute() -> None:
            path = installer.LOG_FILE
            if not path.exists():
                self.emit("files-log", "Nessun installer.log trovato.")
                return
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]:
                self.emit("files-log", line)

        self.run_worker(execute, thread=True)

    def action_refresh_all(self) -> None:
        self.refresh_dashboard()
        self.refresh_models(self.query_one("#model-search", Input).value.strip())
        self.refresh_server_status()


def threading_main() -> bool:
    import threading

    return threading.current_thread() is threading.main_thread()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AirLLM management TUI (Textual)")
    parser.add_argument("--tab", default="", help="Open a specific tab: dashboard, models, chat, server, settings, logs")
    args = parser.parse_args(argv)
    AirLLMApp(initial_tab=args.tab).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
