use crate::split::{Script, split};
use ax1s_db::Engine::{self, MySql, Postgres, Sqlite};

fn read(engine: Engine, text: &str) -> Script {
    split(text, engine).unwrap_or_else(|error| panic!("{engine:?}: {error}\n{text}"))
}

fn count(engine: Engine, text: &str) -> usize {
    read(engine, text).up.len()
}

const ALL: [Engine; 3] = [Postgres, MySql, Sqlite];

#[test]
fn parts_statements_and_lines() {
    let text = "-- no transaction\n-- why; not\ncreate table a (x int); ;\n\n/* ; */ select 1\n\
                --  Down \ndrop table a;\n-- the end";
    for engine in ALL {
        let script = read(engine, text);
        assert!(script.no_transaction);
        let up: Vec<_> = script.up.iter().map(|s| (s.line, s.sql.as_str())).collect();
        assert_eq!(up, [(3, "create table a (x int)"), (5, "select 1")]);
        let down = script.down.unwrap();
        assert_eq!(
            (down.len(), down[0].line, down[0].sql.as_str()),
            (1, 7, "drop table a")
        );
    }
    // Only a line of its own, and only at the top.
    let script = read(
        Postgres,
        "select 1; -- down\nselect 2;\n-- no transaction\nselect '\n-- down\n'",
    );
    assert_eq!(
        (script.up.len(), script.down, script.no_transaction),
        (3, None, false)
    );
    assert!(split("a;\n-- down\nb;\n-- down\nc", Postgres).is_err());
}

#[test]
fn quotes_and_comments_hide_what_is_in_them() {
    for engine in ALL {
        assert_eq!(
            count(
                engine,
                "select 'a;''b;', \"c;\"\"d;\" /* ; ' */; select 2 -- ; '\n"
            ),
            2
        );
    }
    assert_eq!(
        count(
            MySql,
            r"select 'it\'s;', `a;b` # ; '
        ; select 5--3; select 2"
        ),
        3
    );
    assert_eq!(count(MySql, "/*!40101 set names utf8mb4 */; select 1"), 2);
    assert_eq!(count(Sqlite, "select [a;b], `c;d`, 'e\\'; select 2"), 2);
    assert_eq!(count(Postgres, r"select E'it\'s;', 'c:\'; select 2"), 2);
    assert_eq!(
        count(
            Postgres,
            "/* a /* b; */ c; */ select 1; select $1; select a$b$; select 2"
        ),
        4
    );
    assert_eq!(
        count(
            Postgres,
            "do $$ begin x; end $$; do $a$ $$ ; $b$ ; $a$; select 1"
        ),
        3
    );
    for (engine, text) in [
        (Postgres, "select 1;\nselect 'a"),
        (Postgres, "select 1;\ndo $x$ $$"),
        (MySql, "select 1;\n/* a"),
        (
            Sqlite,
            "select 1;\ncreate trigger t after insert on a begin select 1;",
        ),
    ] {
        let error = split(text, engine).unwrap_err();
        assert!(error.message().starts_with("line 2: "), "{error}");
    }
}

#[test]
fn bodies_stay_whole() {
    let trigger = "create temp trigger t after update on a begin
        update a set x = case when new.end then 1 else 2 end; delete from b; end; select 1";
    assert_eq!(count(Sqlite, trigger), 2);
    let function = "create or replace function f() returns int language sql begin atomic
        select 1; select case when true then 2 end; end; select 1";
    assert_eq!(count(Postgres, function), 2);
    let procedure = "create definer=`root`@`%` procedure p() begin
        declare i int default 0;
        while i < 3 do if i = 1 then set i = 2; end if; set i = i + 1; end while;
        case i when 3 then select 1; else begin end; end case;
        select case when i = 3 then 1 end;
        l: loop leave l; end loop; repeat set i = 0; until i = 0 end repeat;
        end; select 1";
    assert_eq!(count(MySql, procedure), 2);
    // Columns with such names are not bodies, and a transaction is not either.
    for engine in ALL {
        assert_eq!(
            count(
                engine,
                "create table event (begin_at int, trigger_id int); begin; end"
            ),
            3
        );
    }
    let delimiter =
        "delimiter //\ncreate procedure p() begin select 1; end//\nDELIMITER ;\nselect 1;";
    let script = read(MySql, delimiter);
    assert_eq!(script.up[0].sql, "create procedure p() begin select 1; end");
    assert_eq!(script.up.len(), 2);
    let dollars = "delimiter $$\ncreate procedure p() begin select 1; end$$\ndelimiter ;\nselect 1";
    assert_eq!(count(MySql, dollars), 2);
}
