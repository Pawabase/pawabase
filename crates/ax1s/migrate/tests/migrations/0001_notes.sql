create table notes (id bigint primary key, text varchar(100) not null);

-- down
drop table notes;
