CREATE TABLE IF NOT EXISTS clock (id INTEGER PRIMARY KEY CHECK(id=1), tick INTEGER NOT NULL) STRICT;
INSERT OR IGNORE INTO clock VALUES (1,0);
CREATE TABLE IF NOT EXISTS item (
  code TEXT PRIMARY KEY, title TEXT NOT NULL, head INTEGER NOT NULL DEFAULT 0,
  frozen INTEGER NOT NULL DEFAULT 0 CHECK(frozen IN (0,1))
) STRICT;
CREATE TABLE IF NOT EXISTS staff (
  name TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('restorer','reviewer','curator')),
  enabled INTEGER NOT NULL CHECK(enabled IN (0,1))
) STRICT;
CREATE TABLE IF NOT EXISTS blob (
  digest TEXT PRIMARY KEY, length INTEGER NOT NULL, held INTEGER NOT NULL DEFAULT 0 CHECK(held IN (0,1)),
  restricted INTEGER NOT NULL DEFAULT 0 CHECK(restricted IN (0,1)),
  introduced INTEGER NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS revision (
  item TEXT NOT NULL REFERENCES item(code), number INTEGER NOT NULL, parent INTEGER NOT NULL,
  identity TEXT NOT NULL, submitted_by TEXT NOT NULL REFERENCES staff(name), tick INTEGER NOT NULL,
  reason TEXT NOT NULL, fingerprint TEXT NOT NULL,
  PRIMARY KEY(item,number), UNIQUE(item,identity)
) STRICT;
CREATE TABLE IF NOT EXISTS material (
  item TEXT NOT NULL, revision INTEGER NOT NULL, path TEXT NOT NULL, classification TEXT NOT NULL,
  digest TEXT NOT NULL REFERENCES blob(digest), derived_from TEXT, display TEXT NOT NULL,
  PRIMARY KEY(item,revision,path),
  FOREIGN KEY(item,revision) REFERENCES revision(item,number),
  FOREIGN KEY(item,revision,derived_from) REFERENCES material(item,revision,path) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE INDEX IF NOT EXISTS material_by_blob ON material(digest,item,revision);
CREATE TABLE IF NOT EXISTS packet (
  id TEXT PRIMARY KEY, item TEXT NOT NULL, revision INTEGER NOT NULL,
  audience TEXT NOT NULL CHECK(audience IN ('classroom','archive')),
  requested_by TEXT NOT NULL REFERENCES staff(name), reviewed_by TEXT REFERENCES staff(name),
  requested_at INTEGER NOT NULL, reviewed_at INTEGER, until INTEGER NOT NULL,
  label TEXT NOT NULL, selection TEXT NOT NULL, fingerprint TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('pending','approved','revoked','rejected')),
  FOREIGN KEY(item,revision) REFERENCES revision(item,number),
  CHECK(reviewed_by IS NULL OR reviewed_by <> requested_by)
) STRICT;
CREATE INDEX IF NOT EXISTS packets_by_item ON packet(item,state);
CREATE TABLE IF NOT EXISTS export (
  id TEXT PRIMARY KEY, packet TEXT NOT NULL REFERENCES packet(id), actor TEXT NOT NULL REFERENCES staff(name),
  state TEXT NOT NULL CHECK(state IN ('queued','ready','withdrawn')),
  created_at INTEGER NOT NULL, completed_at INTEGER, digest TEXT, length INTEGER,
  CHECK((digest IS NULL) = (length IS NULL))
) STRICT;
CREATE INDEX IF NOT EXISTS exports_by_packet ON export(packet,state);
CREATE TABLE IF NOT EXISTS condition (
  id INTEGER PRIMARY KEY, digest TEXT NOT NULL REFERENCES blob(digest), opened INTEGER NOT NULL,
  reason TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('open','closed')), closed INTEGER,
  opened_by TEXT NOT NULL REFERENCES staff(name),
  inventory_reference TEXT, cleared_by TEXT REFERENCES staff(name)
) STRICT;
CREATE UNIQUE INDEX IF NOT EXISTS active_condition ON condition(digest) WHERE state='open';
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, tick INTEGER NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL,
  subject TEXT NOT NULL, detail TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS audit_by_subject ON audit(subject,id);
CREATE TABLE IF NOT EXISTS handoff (
  id TEXT PRIMARY KEY,
  export TEXT NOT NULL REFERENCES export(id),
  actor TEXT NOT NULL REFERENCES staff(name),
  directory_device TEXT NOT NULL,
  directory_inode TEXT NOT NULL,
  requested INTEGER NOT NULL,
  completed INTEGER,
  digest TEXT,
  CHECK((completed IS NULL)=(digest IS NULL))
) STRICT;
CREATE INDEX IF NOT EXISTS handoff_by_export ON handoff(export,id);

CREATE TABLE IF NOT EXISTS tray (
  id TEXT PRIMARY KEY,
  item TEXT NOT NULL REFERENCES item(code),
  parent INTEGER NOT NULL,
  actor TEXT NOT NULL REFERENCES staff(name),
  fingerprint TEXT NOT NULL,
  spec TEXT NOT NULL,
  queued_at INTEGER NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('queued','admitted','cancelled')),
  settled_at INTEGER,
  revision INTEGER,
  FOREIGN KEY(item,revision) REFERENCES revision(item,number)
) STRICT;
CREATE INDEX IF NOT EXISTS tray_by_item ON tray(item,state,id);
CREATE TABLE IF NOT EXISTS scrub (
  id TEXT PRIMARY KEY, item TEXT, actor TEXT NOT NULL REFERENCES staff(name), created INTEGER NOT NULL,
  completed INTEGER, capture_through TEXT
) STRICT;
CREATE TABLE IF NOT EXISTS scrub_member (
  run TEXT NOT NULL REFERENCES scrub(id), digest TEXT NOT NULL REFERENCES blob(digest),
  length INTEGER NOT NULL, verdict TEXT CHECK(verdict IN ('verified','unhealthy','held')),
  inspected INTEGER, condition INTEGER REFERENCES condition(id), PRIMARY KEY(run,digest)
) STRICT;
CREATE TABLE IF NOT EXISTS source_fragment (
  digest TEXT PRIMARY KEY,
  item TEXT NOT NULL, revision INTEGER NOT NULL, source_path TEXT NOT NULL,
  source_length INTEGER NOT NULL,
  range_start INTEGER, range_end INTEGER, length INTEGER NOT NULL,
  registered_by TEXT NOT NULL REFERENCES staff(name), registered_at INTEGER NOT NULL,
  protection TEXT NOT NULL CHECK(protection IN ('open','protected')),
  FOREIGN KEY(item,revision,source_path) REFERENCES material(item,revision,path),
  CHECK((range_start IS NULL) = (range_end IS NULL)),
  CHECK(range_start IS NULL OR (range_start >= 0 AND range_end > range_start AND range_end <= source_length))
) STRICT;
CREATE TABLE IF NOT EXISTS sanitization_case (
  id TEXT PRIMARY KEY,
  item TEXT NOT NULL, revision INTEGER NOT NULL,
  preview_path TEXT NOT NULL, preview_digest TEXT NOT NULL REFERENCES blob(digest),
  submitted_by TEXT NOT NULL REFERENCES staff(name), submitted_at INTEGER NOT NULL,
  reviewed_by TEXT REFERENCES staff(name), reviewed_at INTEGER,
  treatment TEXT NOT NULL, checks TEXT NOT NULL, fingerprint TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('pending','approved','rejected')),
  reject_reason TEXT,
  FOREIGN KEY(item,revision,preview_path) REFERENCES material(item,revision,path),
  CHECK(reviewed_by IS NULL OR reviewed_by <> submitted_by)
) STRICT;
CREATE TABLE IF NOT EXISTS sanitization_scope (
  case_id TEXT NOT NULL REFERENCES sanitization_case(id),
  fragment TEXT NOT NULL REFERENCES source_fragment(digest),
  included INTEGER NOT NULL CHECK(included IN (0,1)),
  PRIMARY KEY(case_id,fragment)
) STRICT;
CREATE INDEX IF NOT EXISTS scope_by_fragment ON sanitization_scope(fragment,case_id);
CREATE INDEX IF NOT EXISTS cases_by_preview ON sanitization_case(preview_digest,state);
CREATE TABLE IF NOT EXISTS fragment_event (
  id INTEGER PRIMARY KEY, fragment TEXT NOT NULL REFERENCES source_fragment(digest),
  kind TEXT NOT NULL CHECK(kind IN ('protected','released')),
  reason TEXT NOT NULL, actor TEXT NOT NULL REFERENCES staff(name), tick INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS fragment_events ON fragment_event(fragment,id);
