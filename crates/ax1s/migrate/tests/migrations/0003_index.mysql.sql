create index notes_text on notes (text);

-- down
drop index notes_text on notes;
