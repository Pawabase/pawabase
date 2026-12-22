/*
 * The design system. Every shared piece of Studio and the dashboard comes from here; pages compose these and use Tailwind utilities
 * (with the tokens in src/index.css) for layout. Add a variant here rather than restyling a piece in a page.
 */
export { cn } from "@/shared/ui/cn";
export { Avatar, initials, NameTile, UpgradeButton } from "@/shared/ui/bar";
export { DotGlyph } from "@/shared/ui/texture";
export { DotProgress, DotSpinner, LiveMark, markPoints, PlanetLoader, SetupCells } from "@/shared/ui/loader";
export { celebrate, Fireworks } from "@/shared/ui/celebrate";
export { Ink, Ticker, useInk } from "@/shared/ui/motion";
export { AddRow, InPanel, Button, buttonClass, buttonVariants, ChoiceStyle, Choices, Field, IconButton, Input, JsonInput, KeyValue, MenuItem, PasswordField, SearchInput, Segmented, Select, Switch, TagInput, Textarea } from "@/shared/ui/controls";
export { Alert, alertVariants, Badge, BetaBadge, badgeVariants, Card, Empty, FlatSections, IconTile, EmptyState, ErrorNote, Figure, Figures, HeaderActions, Loading, PageBody, PageHead, ProjectState, Section, Skeleton, Spinner, stagger, Status, Tile, Toolbar } from "@/shared/ui/surfaces";
export { PageTabs, SectionTabs, SideMenu, sideMenuItemClass, tabInkClass, tabItemClass, Tabs } from "@/shared/ui/navigation";
export { changedCount, Dialog, floatingPanel, MenuAction, MenuEntry, MenuFoot, MenuHead, MenuList, MenuNote, Modal, Popover, SaveBar, Sheet, ToastProvider, useAction, useTask, useToast } from "@/shared/ui/overlays";
export { CodeBlock, copyToClipboard, CopyText, Details, downloadCsv, ExportButton, ExportMenu, formatCell, IdChip, Json, rowEnter, Sparkline, Table, tableFrame, td, th, tr, truncate, until, when } from "@/shared/ui/data";
export { Code, highlightJs } from "@/shared/ui/code";
export { CountUp } from "@/shared/ui/count";
