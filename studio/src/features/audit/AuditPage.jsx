import { useState } from "react";
import { inPlan, NotInPlan } from "@/app/core/plan";
import Layout from "@/app/shell/Layout";
import { Button, PageHead, Table, when } from "@/shared/components/ui";
import { useApi } from "@/app/core/api";
import { studioFetch } from "@/app/core/host";

/** Who changed what in this project. */
export default function Audit({ env }) {
  if (!inPlan("audit")) return <Layout title="Audit log"><PageHead title="Audit log" description="Who changed what in this project, and when." /><NotInPlan title="Audit log" /></Layout>;
  return <Log env={env} />;
}

function Log({ env }) {
  const audit = useApi("/audit", { params: { limit: 100 }, interval: 60000 });
  const [saving, setSaving] = useState(false);
  // a download through the session's own token (never put in the address): fetch the file, then hand it to the browser
  const download = async () => {
    setSaving(true);
    try {
      const response = await studioFetch("/studio/api/platform/audit/export?format=csv");
      if (!response.ok) return;
      const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(await response.blob()), download: `audit-${env}.csv` });
      link.click();
      URL.revokeObjectURL(link.href);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Layout title="Audit log">
      <PageHead title="Audit log" description="Who changed what in this project, and when." actions={<Button disabled={saving} onClick={download}>{saving ? "Exporting" : "Export CSV"}</Button>} />
      <Table
        framed
        state={audit}
        rows={audit.data?.data}
        search="changes"
        text={(r) => `${r.actor || ""} ${r.action} ${r.target || ""}`}
        filters={[{ any: "Any person or key", of: (r) => r.actor }, { any: "Any change", of: (r) => r.action }]}
        empty="No changes recorded yet."
        columns={[
            { label: "When", render: (r) => <span className="whitespace-nowrap text-muted" title={r.created_at}>{when(r.created_at)}</span> },
            { label: "Who", render: (r) => r.actor || <span className="text-faint">Unknown</span> },
            { label: "Change", render: (r) => <code>{r.action}</code> },
            { label: "What", render: (r) => r.target },
        ]}
      />
    </Layout>
  );
}
