create table users (
    id    bigint generated always as identity primary key,
    name  text not null,
    email text not null unique
);

-- down
drop table users;
