//! Scopes that are often wanted together, offered in Studio when a key is made.

pub(super) struct Preset {
    pub id: &'static str,
    pub label: &'static str,
    pub about: &'static str,
    /// Empty: no limit.
    pub scopes: &'static [&'static str],
}

pub(super) const PRESETS: &[Preset] = &[
    Preset {
        id: "full",
        label: "Full access",
        about: "Everything the key's role allows. The default.",
        scopes: &[],
    },
    Preset {
        id: "app-read",
        label: "Read-only app",
        about: "Read rows and files; change nothing.",
        scopes: &["data:read", "storage:read"],
    },
    Preset {
        id: "app",
        label: "App backend",
        about: "Everything your app's own code does: data, files, sign-in, realtime.",
        scopes: &["data:*", "storage:*", "auth:*", "realtime:*"],
    },
    Preset {
        id: "resources-only",
        label: "Resources only",
        about: "Rows and the shape of your data, nothing else.",
        scopes: &["data:*", "resources:*"],
    },
    Preset {
        id: "users-read",
        label: "User directory (read)",
        about: "List and look up users.",
        scopes: &["users:read"],
    },
    Preset {
        id: "users",
        label: "User manager",
        about: "Create, edit and disable users.",
        scopes: &["users:*"],
    },
    Preset {
        id: "webhooks",
        label: "Webhook manager",
        about: "Manage webhooks and see their deliveries.",
        scopes: &["webhooks:*"],
    },
    Preset {
        id: "monitoring",
        label: "Monitoring (read)",
        about: "Logs, metrics and usage, for a dashboard or an alerting tool.",
        scopes: &["monitoring:read"],
    },
    Preset {
        id: "deploy",
        label: "Deploy and configure",
        about: "Change tables, policies, functions, templates, roles, buckets, webhooks and schedules: what a deploy pipeline does.",
        scopes: &[
            "resources:*",
            "roles:*",
            "functions:*",
            "templates:*",
            "secrets:*",
            "buckets:*",
            "webhooks:*",
            "events:*",
        ],
    },
    Preset {
        id: "admin",
        label: "Administrator",
        about: "Manage the whole infrastructure.",
        scopes: &["admin:*"],
    },
];
