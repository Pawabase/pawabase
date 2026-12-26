create table users (
    id    bigint auto_increment primary key,
    name  varchar(50) not null,
    email varchar(200) not null unique
);

-- down
drop table users;
