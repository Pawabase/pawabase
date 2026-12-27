// What Studio knows about each definition kind: how rows are keyed, what a
// new one starts as, and which fields are shown in the list.
const field = (name, type, extra = {}) => ({ name, type, ...extra });

export const KINDS = {
  schemas: {
    title: "Schemas",
    description: "Reusable field sets. Tables reference them; they compile to Pydantic models and OpenAPI.",
    columns: ["name", "description"],
    blank: { name: "", description: "", fields: [{ name: "", type: "string" }] },
    template: { name: "Address", description: "", fields: [field("street", "string", { required: true }), field("city", "string", { required: true }), field("postcode", "string")] },
  },
  policies: {
    title: "Policies",
    description: "Named conditions. Reference them anywhere a policy is accepted; equality checks are pushed down to SQL.",
    columns: ["name", "description"],
    blank: { name: "", description: "", condition: { authenticated: true } },
    template: { name: "own_rows", description: "Signed-in users see their own rows", condition: { all: [{ authenticated: true }, { owner: "user_id" }] } },
  },
  resources: {
    title: "Resources",
    description: "Tables exposed as REST at /rest/v1/<name>, guarded per operation by policies.",
    columns: ["name", "table", "description"],
    blank: { name: "", description: "", id_type: "ulid", fields: [{ name: "", type: "string", required: true }], operations: { list: { enabled: true, policy: "authenticated" }, get: { enabled: true, policy: "authenticated" }, create: { enabled: true, policy: "authenticated" }, update: { enabled: true, policy: "owner" }, delete: { enabled: true, policy: "owner" } }, relations: [], cache_ttl: 0, events: true, realtime: false, capture: false, timestamps: true },
    template: {
      name: "todos",
      description: "",
      id_type: "ulid",
      // Works in a new environment as it is: built-in policies only, and user_id is filled with the signed-in user on create.
      fields: [field("title", "string", { required: true, max_length: 200 }), field("done", "boolean", { default: false })],
      owner_field: "user_id",
      operations: {
        list: { enabled: true, policy: "owner:user_id" },
        get: { enabled: true, policy: "owner:user_id" },
        create: { enabled: true, policy: "authenticated" },
        update: { enabled: true, policy: "owner:user_id" },
        delete: { enabled: true, policy: "owner:user_id" },
      },
      relations: [],
      cache_ttl: 0,
    },
  },
  buckets: {
    title: "Buckets",
    description: "Where uploaded files live, and who may read and write them.",
    key: "name",
    columns: ["name", "public"],
    blank: { name: "", description: "", public: false, read_policy: null, write_policy: "authenticated", list_policy: "authenticated", update_policy: null, delete_policy: null, accepts: [], max_bytes: 0, signed_uploads: true, signed_downloads: false, transforms: {}, cache_max_age: 0 },
    template: { name: "avatars", description: "", public: true, read_policy: null, write_policy: "authenticated", list_policy: "authenticated", update_policy: null, delete_policy: null, accepts: ["image/*"], max_bytes: 5242880, signed_uploads: true, signed_downloads: false, transforms: { enabled: true, formats: ["webp", "jpeg"], max_width: 2048, max_height: 2048 }, cache_max_age: 0 },
  },
};

const SERVER_FIELDS = ["id", "environment", "environment_id", "created_at", "updated_at", "version", "secret_ciphertext", "has_secret"];

/** The editable body of a stored definition. */
export function editable(item) {
  const body = { ...item };
  for (const f of SERVER_FIELDS) delete body[f];
  return body;
}

export function keyOf(kind, item) {
  return item[KINDS[kind]?.key || "name"];
}
