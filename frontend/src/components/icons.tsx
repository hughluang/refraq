"use client";

import type { ComponentType } from "react";
import {
  IconActivity,
  IconAdjustments,
  IconAlertTriangle,
  IconApps,
  IconArchive,
  IconArrowDown,
  IconArrowRight,
  IconArrowUp,
  IconArrowBackUp,
  IconArrowForwardUp,
  IconArrowsExchange,
  IconArrowsMaximize,
  IconArrowsJoin2,
  IconArrowsSplit2,
  IconArrowsSort,
  IconBan,
  IconBinaryTree2,
  IconBolt,
  IconBook,
  IconBox,
  IconBrain,
  IconBriefcase,
  IconBuilding,
  IconBuildingFactory2,
  IconBuildingWarehouse,
  IconCalendarTime,
  IconChartBar,
  IconCheck,
  IconChevronDown,
  IconChevronLeft,
  IconChevronRight,
  IconChevronUp,
  IconCircleDashed,
  IconCircleFilled,
  IconCircleX,
  IconClock,
  IconCode,
  IconClipboard,
  IconCompass,
  IconCopy,
  IconCopyOff,
  IconCopyPlus,
  IconCut,
  IconLoader,
  IconDatabase,
  IconDatabaseSearch,
  IconDeviceDesktop,
  IconDotsVertical,
  IconEye,
  IconEyeOff,
  IconFilter,
  IconForms,
  IconGripVertical,
  IconHandFinger,
  IconHistory,
  IconInbox,
  IconIdBadge,
  IconInfoCircle,
  IconKey,
  IconKeyboard,
  IconLanguage,
  IconLayoutDashboard,
  IconLayoutGrid,
  IconLayoutRows,
  IconLayersLinked,
  IconList,
  IconListCheck,
  IconLock,
  IconMoon,
  IconNote,
  IconPackage,
  IconPalette,
  IconPencil,
  IconPlayerPlayFilled,
  IconPlug,
  IconPlugConnected,
  IconPlus,
  IconRefresh,
  IconRepeat,
  IconRoute,
  IconSearch,
  IconSend,
  IconSettings,
  IconShieldCheck,
  IconShieldLock,
  IconShoppingCart,
  IconSitemap,
  IconSparkles,
  IconStack2,
  IconSun,
  IconTable,
  IconTag,
  IconTableImport,
  IconTablePlus,
  IconTrash,
  IconTrendingUp,
  IconUserCircle,
  IconUsers,
  IconUsersGroup,
  IconVariable,
  IconMail,
  IconMap,
  IconWebhook,
  IconWorld,
  IconWorldWww,
  IconX,
  IconZoomIn,
  IconZoomOut,
  type IconProps,
} from "@tabler/icons-react";

export const ICON_SIZE = 16;
export const ICON_STROKE = 1.5;

type IconComponent = ComponentType<IconProps>;

function withDefaults(Component: IconComponent) {
  function ConsoleIcon({
    size = ICON_SIZE,
    stroke = ICON_STROKE,
    ...props
  }: IconProps) {
    return <Component size={size} stroke={stroke} {...props} />;
  }
  return ConsoleIcon;
}

export const AdjustmentsIcon = withDefaults(IconAdjustments);
export const SortIcon = withDefaults(IconArrowsSort);
export const SortAscIcon = withDefaults(IconArrowUp);
export const SortDescIcon = withDefaults(IconArrowDown);
export const AlertIcon = withDefaults(IconAlertTriangle);
export const CheckIcon = withDefaults(IconCheck);
export const CircleDashedIcon = withDefaults(IconCircleDashed);
export const ClockIcon = withDefaults(IconClock);
export const ErrorIcon = withDefaults(IconCircleX);
export const LoaderIcon = withDefaults(IconLoader);
export const UndoIcon = withDefaults(IconArrowBackUp);
export const RedoIcon = withDefaults(IconArrowForwardUp);
export const StatusDotIcon = withDefaults(IconCircleFilled);
export const DesktopIcon = withDefaults(IconDeviceDesktop);
export const DotsIcon = withDefaults(IconDotsVertical);
export const EmptyIcon = withDefaults(IconInbox);
export const InfoIcon = withDefaults(IconInfoCircle);
export const LanguageIcon = withDefaults(IconLanguage);
export const ListIcon = withDefaults(IconList);
export const MoonIcon = withDefaults(IconMoon);
export const PencilIcon = withDefaults(IconPencil);
export const PlayIcon = withDefaults(IconPlayerPlayFilled);
export const PlusIcon = withDefaults(IconPlus);
export const VersionsIcon = withDefaults(IconStack2);
export const SunIcon = withDefaults(IconSun);
export const CloseIcon = withDefaults(IconX);
export const SearchIcon = withDefaults(IconSearch);
export const NavCollapseIcon = withDefaults(IconChevronLeft);
export const NavExpandIcon = withDefaults(IconChevronRight);
export const ChevronDownIcon = withDefaults(IconChevronDown);
export const ChevronUpIcon = withDefaults(IconChevronUp);
export const EyeIcon = withDefaults(IconEye);
export const EyeOffIcon = withDefaults(IconEyeOff);
export const BanIcon = withDefaults(IconBan);
export const LockIcon = withDefaults(IconLock);
export const ShieldLockIcon = withDefaults(IconShieldLock);
export const UsersGroupIcon = withDefaults(IconUsersGroup);
export const RoleBadgeIcon = withDefaults(IconIdBadge);
export const KeyIcon = withDefaults(IconKey);
export const TableIcon = withDefaults(IconTable);
export const UserIcon = withDefaults(IconUserCircle);
export const AgentIcon = withDefaults(IconBrain);
export const FitViewIcon = withDefaults(IconArrowsMaximize);
export const KeyboardIcon = withDefaults(IconKeyboard);
export const MinimapIcon = withDefaults(IconMap);
export const NoteIcon = withDefaults(IconNote);
export const ZoomInIcon = withDefaults(IconZoomIn);
export const ZoomOutIcon = withDefaults(IconZoomOut);

export const BoltIcon = withDefaults(IconBolt);
export const BoxIcon = withDefaults(IconBox);
export const CalendarTimeIcon = withDefaults(IconCalendarTime);
export const CodeIcon = withDefaults(IconCode);
export const CopyIcon = withDefaults(IconCopy);
export const CopyOffIcon = withDefaults(IconCopyOff);
export const CutIcon = withDefaults(IconCut);
export const DuplicateIcon = withDefaults(IconCopyPlus);
export const PasteIcon = withDefaults(IconClipboard);
export const DatabaseIcon = withDefaults(IconDatabase);
export const DatabaseSearchIcon = withDefaults(IconDatabaseSearch);
export const LayoutRowsIcon = withDefaults(IconLayoutRows);
export const FilterIcon = withDefaults(IconFilter);
export const FormsIcon = withDefaults(IconForms);
export const HandFingerIcon = withDefaults(IconHandFinger);
export const HistoryIcon = withDefaults(IconHistory);
export const JoinIcon = withDefaults(IconArrowsJoin2);
export const HttpIcon = withDefaults(IconWorldWww);
export const MailIcon = withDefaults(IconMail);
export const PlugConnectedIcon = withDefaults(IconPlugConnected);
export const RepeatIcon = withDefaults(IconRepeat);
export const RouteIcon = withDefaults(IconRoute);
export const SendIcon = withDefaults(IconSend);
export const SplitIcon = withDefaults(IconArrowsSplit2);
export const SubchannelIcon = withDefaults(IconArrowsExchange);
export const TableImportIcon = withDefaults(IconTableImport);
export const TablePlusIcon = withDefaults(IconTablePlus);
export const TagIcon = withDefaults(IconTag);
export const TrashIcon = withDefaults(IconTrash);
export const VariableIcon = withDefaults(IconVariable);
export const WebhookIcon = withDefaults(IconWebhook);

export const BuildingIcon = withDefaults(IconBuilding);
export const FactoryIcon = withDefaults(IconBuildingFactory2);
export const WarehouseIcon = withDefaults(IconBuildingWarehouse);
export const ShoppingCartIcon = withDefaults(IconShoppingCart);
export const PackageIcon = withDefaults(IconPackage);
export const ShieldCheckIcon = withDefaults(IconShieldCheck);
export const BriefcaseIcon = withDefaults(IconBriefcase);
export const ArchiveIcon = withDefaults(IconArchive);
export const SitemapIcon = withDefaults(IconSitemap);
export const TopologyIcon = withDefaults(IconBinaryTree2);
export const LayoutGridIcon = withDefaults(IconLayoutGrid);
export const GripVerticalIcon = withDefaults(IconGripVertical);
export const RefreshIcon = withDefaults(IconRefresh);
export const ArrowRightIcon = withDefaults(IconArrowRight);
export const SparklesIcon = withDefaults(IconSparkles);
export const ChartBarIcon = withDefaults(IconChartBar);
export const CompassIcon = withDefaults(IconCompass);
export const LayersLinkedIcon = withDefaults(IconLayersLinked);
export const TrendingUpIcon = withDefaults(IconTrendingUp);

/** Kebab-case Tabler names emitted by the Console Module catalog seed. */
const MODULE_ICONS: Record<string, ReturnType<typeof withDefaults>> = {
  "layout-dashboard": withDefaults(IconLayoutDashboard),
  "stack-2": withDefaults(IconStack2),
  users: withDefaults(IconUsers),
  "users-group": withDefaults(IconUsersGroup),
  "id-badge": withDefaults(IconIdBadge),
  plug: withDefaults(IconPlug),
  "shield-lock": withDefaults(IconShieldLock),
  key: withDefaults(IconKey),
  database: withDefaults(IconDatabase),
  table: withDefaults(IconTable),
  "arrows-exchange": withDefaults(IconArrowsExchange),
  box: withDefaults(IconBox),
  book: withDefaults(IconBook),
  tag: withDefaults(IconTag),
  route: withDefaults(IconRoute),
  variable: withDefaults(IconVariable),
  "chart-bar": withDefaults(IconChartBar),
  activity: withDefaults(IconActivity),
  "list-check": withDefaults(IconListCheck),
  clock: withDefaults(IconClock),
  settings: withDefaults(IconSettings),
  palette: withDefaults(IconPalette),
  webhook: withDefaults(IconWebhook),
  mail: withDefaults(IconMail),
  world: withDefaults(IconWorld),
  lock: withDefaults(IconLock),
  brain: withDefaults(IconBrain),
  "user-circle": withDefaults(IconUserCircle),
};

const ModuleFallbackIcon = withDefaults(IconApps);

export function moduleIcon(name: string | null | undefined) {
  if (!name) return ModuleFallbackIcon;
  return MODULE_ICONS[name] ?? ModuleFallbackIcon;
}
