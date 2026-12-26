import { useQuery } from "@tanstack/react-query";
import { roles } from "@/api/auth";
import type { Access } from "@/api/functions";
import { Select, Tags } from "@/ui";

const WORDS = { public: "Anyone", key: "Any app with a key", signed_in: "Signed in" } as const;
export const sayAccess = (access: Access) => (typeof access === "string" ? WORDS[access] : access.join(", "));
export function AccessPicker({ value, onChange }: { value: Access; onChange: (value: Access) => void }) {
  const known = useQuery({ ...roles, enabled: Array.isArray(value) });
  return (
    <div className="flex flex-col gap-2">
      <Select label="Who can call it" value={Array.isArray(value) ? "roles" : value} onChange={(next) => onChange(next === "roles" ? [] : (next as Access))} options={[...Object.entries(WORDS).map(([key, label]) => ({ value: key, label, hint: key === "public" ? "No key needed: a webhook, a page" : undefined })), { value: "roles", label: "People with a role" }]} />
      {Array.isArray(value) && <Tags label="Roles" value={value} onChange={onChange} suggest={known.data?.map((role) => role.key)} placeholder="admin" />}
    </div>
  );
}
