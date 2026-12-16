"""Project-first browsing of the catalogue's marked folders."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QLabel, QTabWidget

from .config import APP_NAME
from .list_ui import BrowserWorkspace, ListTableView, StandardTableModel, TableColumn
from .project_marker import catalogued_markers


@dataclass(frozen=True)
class ProjectLocation:
    volume_id: int
    volume: str
    connected: bool
    folder: str


@dataclass(frozen=True)
class Project:
    identifier: str
    name: str
    locations: list[ProjectLocation]
    volumes: int
    connected: int


class ProjectsView(BrowserWorkspace):
    folder_requested = Signal(int, str)

    def __init__(self, connection_column: TableColumn):
        projects = ListTableView()
        super().__init__(projects, "Filter projects by any visible field", "Project Overview")
        self.projects = projects
        self.projects.setObjectName("projectTable")
        self.project_model = StandardTableModel([
            TableColumn("Project", lambda p: p.name),
            TableColumn("Volumes", lambda p: p.volumes),
            TableColumn("Connected", lambda p: p.connected),
            TableColumn("Project ID", lambda p: p.identifier),
        ], self)
        self.projects.setModel(self.project_model)

        self.details = {
            "Project": self.overview.add_field("Project", 0, 0, wrap=True),
            "Volumes": self.overview.add_field("Volumes", 0, 2),
            "Connected": self.overview.add_field("Connected", 0, 4),
            "Project ID": self.overview.add_field("Project ID", 1, 0, span=5),
        }

        self.locations = ListTableView()
        self.locations.setObjectName("projectLocationsTable")
        self.location_model = StandardTableModel([
            TableColumn("Volume", lambda loc: loc.volume),
            connection_column,
            TableColumn("Project folder", lambda loc: loc.folder or "/"),
        ], self)
        self.locations.setModel(self.location_model)
        tabs = QTabWidget()
        tabs.setObjectName("workspaceTabs")
        tabs.addTab(self.locations, "Volume Locations")
        self.content_layout.addWidget(tabs, 1)
        self.empty = QLabel()
        self.empty.setObjectName("mutedLabel")
        self.empty.setWordWrap(True)
        self.list_layout.addWidget(self.empty)
        self.all_projects = []
        self.filter_edit.textChanged.connect(self.filter_projects)
        self.projects.selectionModel().selectionChanged.connect(self.show_locations)
        self.locations.activated.connect(self.open_location)

    def refresh(self, db, connected_path):
        names = {}
        copies = defaultdict(set)
        volumes = db.list_volumes() if db is not None else []
        markers = catalogued_markers(db, volumes) if volumes else {}
        for volume in volumes:
            vid = volume["id"]
            label = db.volume_reference(volume)
            connected = connected_path(volume) is not None
            for path, (identifier, name) in markers[vid].items():
                folder = PurePosixPath(path).parent.as_posix()
                names.setdefault(identifier, name)
                copies[identifier].add(ProjectLocation(vid, label, connected, "" if folder == "." else folder))

        self.all_projects = []
        name_counts = Counter(name.casefold() for name in names.values())
        for identifier, name in names.items():
            locations = sorted(copies[identifier], key=lambda loc: (loc.volume, loc.folder))
            if name_counts[name.casefold()] > 1:
                name = f"{name} ({identifier.removeprefix('marker-')[:8]})"
            self.all_projects.append(Project(
                identifier, name, locations, len({loc.volume_id for loc in locations}),
                len({loc.volume_id for loc in locations if loc.connected}),
            ))
        self.filter_projects()

    def filter_projects(self):
        selected = self.project_model.item_at(self.projects.currentIndex())
        terms = self.filter_edit.text().casefold().split()
        rows = self.all_projects
        if terms:
            rows = []
            for project in self.all_projects:
                text = " ".join(str(col.display(project)) for col in self.project_model.columns).casefold()
                if all(term in text for term in terms):
                    rows.append(project)
        with QSignalBlocker(self.projects.selectionModel()):
            self.project_model.set_items(rows)
            if selected:
                for index, project in enumerate(self.project_model.items):
                    if project.identifier == selected.identifier:
                        self.projects.selectRow(index)
                        break
        self.empty.setText("No matching projects." if self.all_projects else
                           f"No marked projects. Scan a volume containing an {APP_NAME} project marker.")
        self.empty.setVisible(not rows)
        self.show_locations()

    def show_locations(self):
        project = self.project_model.item_at(self.projects.currentIndex())
        for column in self.project_model.columns:
            self.details[column.title].setText(str(column.display(project)) if project else "-")
        previous = self.location_model.item_at(self.locations.currentIndex())
        self.location_model.set_items(project.locations if project else [])
        if previous:
            for index, location in enumerate(self.location_model.items):
                if (location.volume_id, location.folder) == (previous.volume_id, previous.folder):
                    self.locations.selectRow(index)
                    break

    def open_location(self, index):
        location = self.location_model.item_at(index)
        if location:
            self.folder_requested.emit(location.volume_id, location.folder)
