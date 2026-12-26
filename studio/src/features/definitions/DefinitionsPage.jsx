import { useEffect, useState } from "react";
import Layout from "@/app/shell/Layout";
import { useDataSubnav } from "@/app/shell/DataNav";
import { Icon } from "@/shared/components/icons";
import { Button, EmptyState, PageHead, Table } from "@/shared/components/ui";
import { DefinitionSheet, singular } from "@/features/definitions/DefinitionSheet";
import { KINDS, editable, keyOf } from "@/app/core/kinds";
import { del, envPath, post, put, useApi } from "@/app/core/api";

// Only schemas belong to the Data area (they're one of DataNav's own Tools); policies bring no sidebar of their own.
const DATA_KINDS = ["schemas"];

const RENDER = { name: (r) => <b>{r.name}</b> };

export default function Definitions({ env, kind }) {
  const meta = KINDS[kind];
  const base = envPath(env, `/${kind}`);
  const list = useApi(base);
  const { subnav } = useDataSubnav(env, kind);
  const [editing, setEditing] = useState(null);
  const create = () => setEditing({ isNew: true, body: meta.blank || meta.template });
  // what the search looks through: the listed columns and the description
  const text = (row) => [...meta.columns.map((c) => row[c]), row.description, row.name].map((v) => (v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v))).join(" ");
  const noun = meta.title.toLowerCase();
  // ?new=1 (the top bar's New menu) opens the create sheet straight away, once.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (!params.has("new")) return;
    create();
    params.delete("new");
    window.history.replaceState({}, "", `${window.location.pathname}${params.toString() ? `?${params}` : ""}`);
  }, [kind]); // eslint-disable-line react-hooks/exhaustive-deps
  const newButton = (props) => <Button {...props} onClick={create}><Icon name="plus" />New {singular(kind).toLowerCase()}</Button>;
  return (
    <Layout title={meta.title} subnav={DATA_KINDS.includes(kind) ? subnav : undefined}>
      <PageHead title={meta.title} description={meta.description} actions={newButton({ variant: "primary" })} />
      <Table
        key={kind}
        framed
        state={list}
        rows={list.data?.data}
        search={noun}
        text={text}
        empty={<EmptyState title={`No ${noun} yet`} action={newButton({})} />}
        onRowClick={(row) => setEditing({ isNew: false, key: keyOf(kind, row), body: editable(row) })}
        columns={meta.columns.map((c) => ({ label: c.replace(/_/g, " "), key: c, render: RENDER[c] }))}
      />
      {editing && (
        <DefinitionSheet
          kind={kind}
          env={env}
          editing={editing}
          onSave={(body) => (editing.isNew ? post(base, body) : put(`${base}/${editing.key}`, body))}
          onDelete={() => del(`${base}/${editing.key}`)}
          onClose={(result) => {
            setEditing(null);
            if (result !== undefined) list.reload();
          }}
        />
      )}
    </Layout>
  );
}
