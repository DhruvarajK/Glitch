"""Settings window.

Changes are written straight to the config manager, which notifies the running
pet: sliders and toggles take effect immediately rather than on close.
"""
from __future__ import annotations

import sys
from typing import Callable

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from core.ai.prompts import PERSONALITIES
from core.persistence import credentials
from core.persistence.config import ConfigManager
from core.persistence.database import Database
from core.utils.constants import APP_NAME, ICONS_DIR
from core.utils.logger import get_logger
from core.whtai.client import TASKS_PAGE
from core.whtai.service import (
    CONNECTED,
    CONNECTING,
    FAILED,
    NEEDS_MEMBER,
    NO_KEY,
    WorkService,
)
from ui.glass import (
    Combo,
    DoubleSpin,
    GlassWindow,
    Page,
    Slider,
    Spin,
    Switch,
    button,
    label,
)

log = get_logger("settings")

MODELS = ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"]
START_LABEL = "Open at login" if sys.platform == "darwin" else "Start with Windows"


class SettingsWindow(GlassWindow):
    """Preferences for the pet, its brain and its behaviour."""

    def __init__(
        self,
        config: ConfigManager,
        database: Database | None = None,
        on_clear_memory: Callable[[], None] | None = None,
        reminders=None,
        work: WorkService | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self.db = database
        self.on_clear_memory = on_clear_memory
        self.reminders = reminders
        self.work = work

        self.setWindowTitle(f"{APP_NAME} Settings")
        icon_path = ICONS_DIR / "glitch.ico"
        if not icon_path.exists():
            icon_path = ICONS_DIR / "glitch.png"
        self.setWindowIcon(QIcon(str(icon_path)))
        self.setMinimumSize(660, 420)
        self.resize(760, 600)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        self.add_page("General", "general", self._general_tab())
        self.add_page("AI", "ai", self._ai_tab())
        self.add_page("Voice", "voice", self._voice_tab())
        if work is not None:
            self.add_page("Work", "work", self._work_tab(work))
        self.add_page("Behaviour", "behaviour", self._behaviour_tab())
        self.add_page("Awareness", "awareness", self._awareness_tab())
        self.add_page("Actions", "actions", self._actions_tab())
        self.add_page("Appearance", "appearance", self._appearance_tab())
        self.add_page("Advanced", "advanced", self._advanced_tab())

    # ------------------------------------------------------------- controls
    def _check(self, key: str) -> Switch:
        switch = Switch(bool(self.config.get(key)))
        switch.toggled.connect(lambda checked: self.config.set(key, checked))
        return switch

    def _number(
        self,
        key: str,
        minimum: int,
        maximum: int,
        suffix: str,
        *,
        step: int = 1,
        zero: str = "",
        kind: type = int,
    ) -> QSpinBox:
        """A whole number. `zero` is what to show instead of the minimum."""
        spin = Spin()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(step)
        spin.setSpecialValueText(zero)
        spin.setSuffix(suffix)
        spin.setGroupSeparatorShown(True)
        spin.setValue(int(float(self.config.get(key))))
        spin.valueChanged.connect(lambda value: self.config.set(key, kind(value)))
        return spin

    def _minutes(self, key: str, maximum: int, step: int) -> QSpinBox:
        return self._number(key, 0, maximum, " min", step=step, zero="off")

    def _scaled(
        self, key: str, minimum: int, maximum: int, scale: int, show: str
    ) -> QWidget:
        """A slider with its value beside it, stored as a fraction of `scale`."""
        slider = Slider(minimum, maximum, round(float(self.config.get(key)) * scale))
        value = label(show.format(slider.value() / scale), "muted")
        value.setWordWrap(False)
        value.setFixedWidth(46)
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        def moved(position: int) -> None:
            self.config.set(key, position / scale)
            value.setText(show.format(position / scale))

        slider.valueChanged.connect(moved)
        holder = QWidget()
        holder.setFixedWidth(260)
        holder.setFocusProxy(slider)
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(slider, 1)
        row.addWidget(value)
        return holder

    @staticmethod
    def _side_by_side(*widgets: QWidget) -> QHBoxLayout:
        """The first widget takes whatever room the others leave."""
        row = QHBoxLayout()
        row.setSpacing(8)
        for index, widget in enumerate(widgets):
            row.addWidget(widget, 0 if index else 1)
        return row

    @staticmethod
    def _secret(placeholder: str, name: str) -> QLineEdit:
        field = QLineEdit()
        field.setEchoMode(QLineEdit.Password)
        field.setPlaceholderText(placeholder)
        field.setAccessibleName(name)
        return field

    # ------------------------------------------------------------- sections
    def _general_tab(self) -> Page:
        page = Page("General")
        card = page.card()
        card.row("Movement speed", self._number(
            "movement_speed", 10, 400, " px/s", kind=float
        ))
        card = page.card()
        for key, text in (
            ("always_on_top", "Always on top"),
            ("click_through", "Click through"),
            ("start_with_windows", START_LABEL),
        ):
            switch = Switch(bool(self.config.get(key)))
            switch.toggled.connect(lambda checked, k=key: self._set_toggle(k, checked))
            card.row(text, switch)
        return page

    def _ai_tab(self) -> Page:
        page = Page("AI")
        page.card().row("Enable AI", self._check("ai_enabled"))

        card = page.card("OpenAI API key")
        self.key_status = label(self._key_status_text())
        card.add(self._side_by_side(
            self.key_status, button("Clear", self._clear_api_key)
        ))
        self.key_field = self._secret(
            credentials.masked_api_key() or "sk-...", "OpenAI API key"
        )
        self.key_field.returnPressed.connect(self._save_api_key)
        card.add(self._side_by_side(
            self.key_field, button("Save", self._save_api_key)
        ))

        card = page.card("Replies")
        model = Combo()
        model.setEditable(True)
        model.addItems(MODELS)
        model.setCurrentText(str(self.config.get("ai_model", "gpt-4o-mini")))
        model.currentTextChanged.connect(lambda v: self.config.set("ai_model", v.strip()))
        card.row("Model", model)

        personality = Combo()
        for key in PERSONALITIES:
            personality.addItem(key.replace("_", " ").title(), key)
        current = str(self.config.get("personality", "default"))
        personality.setCurrentIndex(max(0, personality.findData(current)))
        personality.currentIndexChanged.connect(
            lambda i: self.config.set("personality", personality.itemData(i))
        )
        card.row("Personality", personality)

        temperature = DoubleSpin()
        temperature.setRange(0.0, 2.0)
        temperature.setSingleStep(0.1)
        temperature.setValue(float(self.config.get("ai_temperature", 0.8)))
        temperature.valueChanged.connect(lambda v: self.config.set("ai_temperature", v))
        card.row("Temperature", temperature)
        card.row("Conversation memory", self._number(
            "conversation_memory", 2, 100, " messages"
        ))

        card = page.card("Limits")
        card.row("Request limit", self._number(
            "daily_request_limit", 0, 10_000, " per day", zero="no limit"
        ))
        card.row("Token limit", self._number(
            "daily_token_limit", 0, 10_000_000, " tokens per day",
            step=10_000, zero="no limit",
        ))
        if self.db is not None and self.db.available:
            today, totals = self.db.usage_today(), self.db.usage_totals()
            for text, value in (
                ("Spent today",
                 f"{today['requests']:,} requests, "
                 f"{today['input_tokens'] + today['output_tokens']:,} tokens"),
                ("Usage",
                 f"{totals['requests']:,} requests, {totals['input_tokens']:,} in / "
                 f"{totals['output_tokens']:,} out tokens"),
            ):
                spent = label(value, "muted")
                spent.setWordWrap(False)
                card.row(text, spent)
        return page

    # ----------------------------------------------------------------- voice
    def _voice_tab(self) -> Page:
        page = Page("Voice")
        card = page.card()

        engine = Combo()
        if sys.platform == "darwin":
            engine.addItem("On this Mac", "auto")
            engine.addItem("OpenAI", "openai")
        else:
            engine.addItem("OpenAI", "auto")
        engine.setCurrentIndex(max(0, engine.findData(self.config.get("voice_engine"))))
        engine.currentIndexChanged.connect(
            lambda i: self.config.set("voice_engine", engine.itemData(i))
        )
        card.row("Recognise speech with", engine)
        card.row("Send when I stop talking", self._check("voice_auto_send"))

        shortcut = "Cmd+D" if sys.platform == "darwin" else "Ctrl+D"
        page.note(
            f"Press the microphone in the chat box, or {shortcut} while it is open, "
            "and talk. Glitch stops listening when you pause, and your words wait "
            "in the box until you send them."
        )
        if sys.platform == "darwin":
            privacy = (
                "On this Mac, speech is recognised here and the audio never leaves "
                "it. With OpenAI, each recording is sent to OpenAI using the key in "
                "the AI tab and counts towards your daily limits."
            )
        else:
            privacy = (
                "Each recording is sent to OpenAI using the key in the AI tab, and "
                "counts towards your daily limits. Nothing is recorded until you "
                "press the microphone."
            )
        page.note(privacy)
        return page

    # ------------------------------------------------------------------ work
    def _work_tab(self, work: WorkService) -> Page:
        page = Page("Work")

        card = page.card("whtai account")
        self.whtai_status = label("")
        self.whtai_status.setWordWrap(True)
        self.whtai_remove = button("Disconnect", work.remove_key)
        card.add(self._side_by_side(
            self.whtai_status,
            button("Open whtai", lambda: QDesktopServices.openUrl(QUrl(TASKS_PAGE))),
            self.whtai_remove,
        ))
        self.whtai_field = self._secret("whtai_sk_...", "whtai API key")
        self.whtai_field.returnPressed.connect(self._save_whtai_key)
        self.whtai_save = button("Connect", self._save_whtai_key)
        card.add(self._side_by_side(self.whtai_field, self.whtai_save))

        self.whtai_member = Combo()
        self.whtai_member.setMinimumWidth(220)
        self.whtai_member.currentIndexChanged.connect(
            lambda i: i >= 0
            and self.config.set("whtai_member_id", self.whtai_member.itemData(i))
        )
        card.row("I am", self.whtai_member)

        card = page.card("Tasks")
        card.row("Tell me about new tasks", self._check("whtai_notify_new"))
        card.row(
            "Nag me until I start them, every",
            self._minutes("whtai_reminder_minutes", 240, 5),
        )
        card.row("Warn me about deadlines", self._check("whtai_notify_deadlines"))
        card.row("Clock in when I start a task", self._check("whtai_auto_clock_in"))

        card = page.card("The working day")
        for text, key, maximum, step in (
            ("Suggest a task when idle for", "whtai_idle_minutes", 240, 5),
            ("Suggest a break after", "whtai_break_minutes", 720, 15),
            ("Break is too long after", "whtai_long_break_minutes", 240, 5),
            ("Suggest clocking out after", "whtai_clock_out_minutes", 1440, 30),
        ):
            card.row(text, self._minutes(key, maximum, step))

        page.note(
            "Glitch gets crosser each time you ignore a task. Ask for "
            '"my tasks", or say "start the next task", "take a break" or "done with '
            'this task". Glitch answers these itself and never shows your task list '
            "to the AI model."
        )

        work.changed.connect(self._show_whtai)
        work.key_checked.connect(self._on_whtai_key_checked)
        self._show_whtai()
        return page

    def _save_whtai_key(self) -> None:
        key = self.whtai_field.text().strip()
        if not key:
            return
        self.whtai_save.setEnabled(False)
        self.whtai_status.setText("Checking the key...")
        self.work.save_key(key)

    def _on_whtai_key_checked(self, accepted: bool, message: str) -> None:
        self.whtai_save.setEnabled(True)
        if accepted:
            self.whtai_field.clear()
            self._show_whtai()
        else:
            self.whtai_status.setText(message)

    def _show_whtai(self) -> None:
        work = self.work
        name = work.member.name if work.member else ""
        count = len(work.jobs)
        self.whtai_status.setText(
            {
                NO_KEY: "Not connected. Create an API key in whtai and paste it here.",
                CONNECTING: "Connecting...",
                CONNECTED: f"Connected as {name}. {count} open task{'' if count == 1 else 's'}.",
                NEEDS_MEMBER: "Connected. Choose who you are below.",
                FAILED: work.error,
            }[work.connection]
        )
        self.whtai_remove.setEnabled(work.connection != NO_KEY)
        people = [("Whoever the key is for", 0)] + [
            (f"{m.name} ({m.title})" if m.title else m.name, m.id) for m in work.team
        ]
        shown = [
            (self.whtai_member.itemText(i), self.whtai_member.itemData(i))
            for i in range(self.whtai_member.count())
        ]
        with QSignalBlocker(self.whtai_member):
            if shown != people:
                self.whtai_member.clear()
                for label, member_id in people:
                    self.whtai_member.addItem(label, member_id)
            chosen = self.whtai_member.findData(self.config.get("whtai_member_id"))
            self.whtai_member.setCurrentIndex(max(0, chosen))
        self.whtai_member.setEnabled(bool(work.team))

    def _behaviour_tab(self) -> Page:
        page = Page("Behaviour")
        card = page.card("Movement")
        card.row("Autonomous movement", self._check("autonomous_movement"))
        card.row("Roam across monitors", self._check("multi_monitor_roaming"))
        card.row("Walk on windows", self._check("window_walking"))
        card.row("Reaction frequency", self._scaled(
            "reaction_frequency", 0, 30, 10, "{:.1f}x"
        ))

        card = page.card("Sleep")
        card.row("Sleep when idle", self._check("sleep_enabled"))
        card.row("Idle before sleep", self._number(
            "idle_seconds_before_sleep", 10, 7200, " s", kind=float
        ))

        card = page.card("Sound")
        card.row("Sound effects", self._check("sounds_enabled"))
        card.row("Sound volume", self._scaled("sound_volume", 0, 100, 100, "{:.0%}"))
        return page

    def _awareness_tab(self) -> Page:
        page = Page("Awareness")
        card = page.card()
        card.row("Notice what I'm doing", self._check("awareness_enabled"))
        card.row("Write these lines with AI", self._check("awareness_ai_replies"))
        self.titles_switch = Switch(bool(self.config.get("awareness_read_window_titles")))
        self.titles_switch.toggled.connect(self._set_read_titles)
        card.row("Read window titles", self.titles_switch)

        card = page.card("Remarks")
        card.row("Quiet time between remarks", self._number(
            "proactive_cooldown_seconds", 60, 21600, " s", step=60, kind=float
        ))
        card.row("Most remarks a day", self._number(
            "proactive_daily_limit", 0, 100, " per day"
        ))
        page.note(
            "Glitch only ever looks at which apps are running and which one is "
            "in front, plus how long you have been away. Window titles are off "
            "by default and are never sent anywhere. Setting the daily limit to "
            "0 keeps Glitch silent while still letting it react with a face."
        )
        return page

    def _actions_tab(self) -> Page:
        page = Page("Actions")

        card = page.card("Apps Glitch may open when asked")
        self.whitelist_table = QTableWidget(0, 2)
        self.whitelist_table.setObjectName("table")
        self.whitelist_table.setAccessibleName("Apps Glitch may open")
        self.whitelist_table.setHorizontalHeaderLabels(["Say this", "Runs this"])
        self.whitelist_table.setEditTriggers(QAbstractItemView.AllEditTriggers)
        self.whitelist_table.verticalHeader().hide()
        header = self.whitelist_table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)
        self.whitelist_table.setColumnWidth(0, 160)
        self.whitelist_table.setFixedHeight(150)
        self._load_whitelist()
        card.add(self.whitelist_table)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(button("Add", lambda: self.whitelist_table.insertRow(
            self.whitelist_table.rowCount()
        )))
        row.addWidget(button("Remove", self._remove_whitelist_row))
        row.addStretch(1)
        row.addWidget(button("Save apps", self._save_whitelist))
        card.add(row)

        if sys.platform == "darwin":
            page.note('Use the app\'s name, such as "Spotify", or a full path.')
        page.note(
            "Glitch will only start something listed here, and runs it directly "
            "rather than through a command line. Notepad, calculator and paint "
            "work without being listed."
        )

        card = page.card("Pending reminders")
        self.reminder_list = QListWidget()
        self.reminder_list.setObjectName("list")
        self.reminder_list.setAccessibleName("Pending reminders")
        self.reminder_list.setFixedHeight(76)
        self._load_reminders()
        card.add(self.reminder_list)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Cancel all reminders", self._clear_reminders))
        card.add(row)
        return page

    def _load_whitelist(self) -> None:
        entries = dict(self.config.get("app_whitelist", {}) or {})
        self.whitelist_table.setRowCount(len(entries))
        for row, (name, command) in enumerate(sorted(entries.items())):
            self.whitelist_table.setItem(row, 0, QTableWidgetItem(str(name)))
            self.whitelist_table.setItem(row, 1, QTableWidgetItem(str(command)))

    def _remove_whitelist_row(self) -> None:
        row = self.whitelist_table.currentRow()
        if row >= 0:
            self.whitelist_table.removeRow(row)

    def _save_whitelist(self) -> None:
        entries: dict[str, str] = {}
        for row in range(self.whitelist_table.rowCount()):
            name = self.whitelist_table.item(row, 0)
            command = self.whitelist_table.item(row, 1)
            if name and command and name.text().strip() and command.text().strip():
                entries[name.text().strip().lower()] = command.text().strip()
        self.config.set("app_whitelist", entries)
        self._load_whitelist()
        QMessageBox.information(self, APP_NAME, f"{len(entries)} app(s) saved.")

    def _load_reminders(self) -> None:
        self.reminder_list.clear()
        pending = self.reminders.pending() if self.reminders is not None else []
        for reminder in pending:
            due = reminder.due_at.strftime("%H:%M")
            self.reminder_list.addItem(f"{due} - {reminder.text}")
        if not pending:
            self.reminder_list.addItem("Nothing pending.")

    def _clear_reminders(self) -> None:
        if self.reminders is None:
            return
        cancelled = self.reminders.cancel_all()
        self._load_reminders()
        QMessageBox.information(self, APP_NAME, f"{cancelled} reminder(s) cancelled.")

    def _appearance_tab(self) -> Page:
        page = Page("Appearance")
        card = page.card()
        card.row("Pet size", self._scaled("pet_scale", 30, 400, 100, "{:.2f}x"))
        card.row("Animation speed", self._scaled(
            "animation_speed", 25, 300, 100, "{:.2f}x"
        ))
        return page

    def _advanced_tab(self) -> Page:
        page = Page("Advanced")
        debug = Switch(bool(self.config.get("debug", False)))
        debug.toggled.connect(self._set_debug)
        page.card().row("Debug logging", debug)

        card = page.card("Reset")
        card.row(
            "Reset configuration",
            button("Reset...", self._reset_config, "danger"),
            "Puts every setting back to its default.",
        )
        remembered = ""
        if self.db is not None and self.db.available:
            count = len(self.db.memories(limit=1000))
            remembered = f"{count} remembered fact{'' if count == 1 else 's'}."
        card.row(
            "Clear conversations and memory",
            button("Clear...", self._clear_memory, "danger"),
            remembered,
        )
        return page

    # ------------------------------------------------------------- handlers
    def _set_toggle(self, key: str, value: bool) -> None:
        self.config.set(key, value)
        if key == "start_with_windows":
            from ui.autostart import set_autostart

            if not set_autostart(value):
                QMessageBox.warning(
                    self, APP_NAME, "Could not update the startup entry."
                )

    def _set_read_titles(self, enabled: bool) -> None:
        if enabled:
            confirm = QMessageBox.question(
                self,
                APP_NAME,
                "Let Glitch read the title of the window you are using?\n\n"
                "Titles often contain file names, document names and page "
                "titles. They stay on this machine unless AI replies are also "
                "on, in which case they may be sent to the model.",
            )
            if confirm != QMessageBox.Yes:
                # Switching it back off also stores that.
                self.titles_switch.setChecked(False)
                return
        self.config.set("awareness_read_window_titles", enabled)

    def _set_debug(self, enabled: bool) -> None:
        self.config.set("debug", enabled)
        from core.utils.logger import setup_logging

        setup_logging(debug=enabled)

    def _key_status_text(self) -> str:
        masked = credentials.masked_api_key()
        return f"Stored securely ({masked})" if masked else "No API key stored"

    def _save_api_key(self) -> None:
        key = self.key_field.text().strip()
        if not key:
            return
        if credentials.set_api_key(key):
            self.key_field.clear()
            self.key_field.setPlaceholderText(credentials.masked_api_key())
            self.key_status.setText(self._key_status_text())
        else:
            QMessageBox.warning(
                self, APP_NAME, "Could not save the API key to the credential store."
            )

    def _clear_api_key(self) -> None:
        credentials.delete_api_key()
        self.key_field.clear()
        self.key_field.setPlaceholderText("sk-...")
        self.key_status.setText(self._key_status_text())

    def _reset_config(self) -> None:
        confirm = QMessageBox.question(
            self, APP_NAME, "Reset every setting to its default?"
        )
        if confirm == QMessageBox.Yes:
            self.config.reset()
            QMessageBox.information(
                self, APP_NAME, "Settings reset. Restart Glitch to apply them all."
            )

    def _clear_memory(self) -> None:
        confirm = QMessageBox.question(
            self, APP_NAME, "Delete all conversations and remembered facts?"
        )
        if confirm != QMessageBox.Yes:
            return
        if self.db is not None and self.db.available:
            self.db.clear_conversations()
            self.db.clear_memories()
        if self.on_clear_memory:
            self.on_clear_memory()
        QMessageBox.information(self, APP_NAME, "Conversations and memory cleared.")
