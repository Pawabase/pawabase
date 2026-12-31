-- How a table is described goes where the table goes: with it to its new name, and away with it. The columns in it follow theirs.
CREATE FUNCTION studio.follow() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE names jsonb;
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF NOT EXISTS (SELECT 1 FROM pb.present p WHERE p.oid = OLD.oid) THEN
      DELETE FROM studio.kept WHERE kind = 'table' AND name = OLD.name;
    END IF;
    RETURN NULL;
  END IF;
  IF NEW.name <> OLD.name THEN
    DELETE FROM studio.kept WHERE kind = 'table' AND name = NEW.name;
    UPDATE studio.kept SET name = NEW.name, body = body || jsonb_build_object('name', NEW.name, 'table', NEW.name) WHERE kind = 'table' AND name = OLD.name;
  END IF;
  IF OLD.columns IS NOT NULL AND NEW.columns IS NOT NULL AND NEW.columns <> OLD.columns THEN
    SELECT jsonb_object_agg(o.value, n.value) INTO names FROM jsonb_each_text(OLD.columns) o JOIN jsonb_each_text(NEW.columns) n USING (key) WHERE o.value <> n.value;
    IF names IS NOT NULL THEN
      UPDATE studio.kept k SET body = jsonb_set(k.body, '{fields}', (
        SELECT coalesce(jsonb_agg(CASE WHEN names ? (f.value->>'name') THEN f.value || jsonb_build_object('name', names->(f.value->>'name')) ELSE f.value END ORDER BY f.ordinality), '[]')
        FROM jsonb_array_elements(k.body->'fields') WITH ORDINALITY f))
      WHERE k.kind = 'table' AND k.name = NEW.name AND jsonb_typeof(k.body->'fields') = 'array';
    END IF;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER studio_follow AFTER UPDATE OR DELETE ON pb.tables FOR EACH ROW EXECUTE FUNCTION studio.follow();
