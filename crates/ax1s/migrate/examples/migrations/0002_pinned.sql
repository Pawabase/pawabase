alter table notes add column pinned int not null default 0;

-- down
alter table notes drop column pinned;
