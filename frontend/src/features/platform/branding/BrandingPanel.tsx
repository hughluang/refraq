"use client";

import { DisplayField } from "@/components/display/DisplayField";
import { FieldChrome } from "@/components/form/FieldChrome";
import { SwitchField } from "@/components/form/SwitchField";
import { TextField } from "@/components/form/TextField";
import {
  collectNotes,
  type FieldNote,
} from "@/components/form/fieldNotes";
import { presentProblemNotification } from "@/components/feedback/presentProblemNotification";
import { presentSaveFailure } from "@/components/feedback/presentSaveFailure";
import { useConsoleForm } from "@/components/form/useConsoleForm";
import { useLeaveGuardRegistration } from "@/components/navigation/leaveGuard";
import { generateColors } from "@mantine/colors-generator";
import {
  Button,
  ColorInput,
  DEFAULT_THEME,
  FileInput,
  Group,
  Image,
  Paper,
  SimpleGrid,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { useCan, useNotification, useTranslate } from "@refinedev/core";
import { useConsoleNavigation } from "@/components/navigation/useConsoleNavigation";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
} from "react";

import { ConfirmActionModal } from "@/components/feedback/ConfirmActionModal";
import { PageBodySkeleton } from "@/components/feedback/PageBodySkeleton";
import { PageChrome } from "@/components/layout/PageChrome";
import {
  deleteBrandingAsset,
  fetchPublicBranding,
  resetBranding,
  updateBranding,
  uploadBrandingAsset,
} from "@/features/platform/branding/api";
import { useBranding } from "@/features/platform/branding/BrandingProvider";
import {
  contrastRatio,
  isHexColor,
  warnsInsufficientCustomContrast,
} from "@/features/platform/branding/color";
import {
  browserAssetUrl,
  resolveBranding,
} from "@/features/platform/branding/resolve";
import {
  DEFAULT_BRANDING,
  DEFAULT_PRIMARY_COLOR,
  showsRestoreAssetControl,
  type LocalizedBrandingText,
  type PublicBranding,
} from "@/features/platform/branding/types";
import {
  ModuleAction,
  ModuleId,
} from "@/features/console/module-identity";
import { PageTabs, useConsoleTab } from "@/components/layout/consoleTabs";
import { problemMessage } from "@/lib/problem";
import {
  getDefaultLocale,
  isLocale,
  LOCALE_CATALOG,
  SUPPORTED_LOCALES,
  type Locale,
} from "@/providers/locale-catalog";

type FormValues = {
  brandNames: Record<Locale, string>;
  taglines: Record<Locale, string>;
  primaryColor: string;
  showBrandNameWithLogo: boolean;
  showLogo: boolean;
};

type ColorFieldProps = {
  label: string;
  notes?: readonly FieldNote[];
} & Omit<ComponentProps<typeof ColorInput>, "label" | "description">;

function ColorField({ label, notes = [], error, ...props }: ColorFieldProps) {
  const merged = collectNotes(error, notes);
  return (
    <FieldChrome label={label} notes={merged} editSignal={props.value}>
      {({ id, invalid }) => (
        <ColorInput
          {...props}
          id={id}
          format="hex"
          error={invalid || undefined}
        />
      )}
    </FieldChrome>
  );
}

function emptyLocalized(): Record<Locale, string> {
  return Object.fromEntries(
    LOCALE_CATALOG.map(({ code }) => [code, ""]),
  ) as Record<Locale, string>;
}

function formValues(branding: PublicBranding): FormValues {
  return {
    brandNames: {
      ...emptyLocalized(),
      ...branding.brand_names,
    },
    taglines: {
      ...emptyLocalized(),
      ...branding.taglines,
    },
    primaryColor: branding.primary_color ?? "",
    showBrandNameWithLogo: branding.show_brand_name_with_logo,
    showLogo: branding.show_logo,
  };
}

function compactLocalized(
  values: Record<Locale, string>,
): LocalizedBrandingText {
  return Object.fromEntries(
    Object.entries(values)
      .map(([locale, value]) => [locale, value.trim()])
      .filter(([, value]) => value.length > 0),
  ) as LocalizedBrandingText;
}

function useObjectUrl(file: File | null): string | null {
  const url = useMemo(() => (file ? URL.createObjectURL(file) : null), [file]);
  useEffect(
    () => () => {
      if (url) URL.revokeObjectURL(url);
    },
    [url],
  );
  return url;
}

export function BrandingPanel() {
  const t = useTranslate();
  const { refresh } = useConsoleNavigation();
  const { replaceBranding } = useBranding();
  const { open: notify } = useNotification();
  const { data: canWrite } = useCan({
    resource: ModuleId.branding,
    action: ModuleAction.edit,
  });
  const [resetOpened, resetModal] = useDisclosure();
  const [branding, setBranding] = useState<PublicBranding>(DEFAULT_BRANDING);
  const localeTabs = useMemo(
    () => LOCALE_CATALOG.map(({ code }) => ({ value: code })),
    [],
  );
  const { value: localeValue, setTab: setLocaleTab } = useConsoleTab(localeTabs);
  const locale: Locale = isLocale(localeValue) ? localeValue : LOCALE_CATALOG[0].code;
  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [faviconFile, setFaviconFile] = useState<File | null>(null);
  const [logoCleared, setLogoCleared] = useState(false);
  const [faviconCleared, setFaviconCleared] = useState(false);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [resetting, setResetting] = useState(false);
  const loadRef = useRef<() => Promise<void>>(async () => {});
  const form = useConsoleForm<FormValues>({
    mode: "controlled",
    initialValues: formValues(DEFAULT_BRANDING),
    validate: {
      primaryColor: (value) =>
        value.length === 0 || isHexColor(value)
          ? null
          : t("branding.validation.color"),
    },
  });
  const { resetDirty, setValues } = form;
  const assetsDirty =
    logoFile != null || faviconFile != null || logoCleared || faviconCleared;
  useLeaveGuardRegistration(assetsDirty);

  const applyBranding = useCallback(
    (next: PublicBranding) => {
      setBranding(next);
      setValues(formValues(next));
      resetDirty(formValues(next));
      setLogoFile(null);
      setFaviconFile(null);
      setLogoCleared(false);
      setFaviconCleared(false);
    },
    [resetDirty, setValues],
  );

  const publishBranding = useCallback(
    (next: PublicBranding) => {
      applyBranding(next);
      replaceBranding(next);
      refresh();
    },
    [applyBranding, replaceBranding, refresh],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setFailed(false);
    try {
      applyBranding(await fetchPublicBranding());
    } catch (err) {
      setFailed(true);
      presentProblemNotification(t, err, {
        onRetry: () => void loadRef.current(),
      });
    } finally {
      setLoading(false);
    }
  }, [applyBranding, t]);

  loadRef.current = load;

  useEffect(() => {
    void load();
  }, [load]);

  const logoDraftUrl = useObjectUrl(logoFile);
  const faviconDraftUrl = useObjectUrl(faviconFile);
  const logoUrl =
    logoDraftUrl
    ?? (logoCleared ? null : browserAssetUrl(branding.logo_url));
  const faviconUrl =
    faviconDraftUrl
    ?? (faviconCleared ? null : browserAssetUrl(branding.favicon_url));
  const previewColor =
    form.values.primaryColor && isHexColor(form.values.primaryColor)
      ? generateColors(form.values.primaryColor)[6]
      : DEFAULT_THEME.colors.blue[6];
  const contrast = contrastRatio(previewColor);
  const contrastWarning = warnsInsufficientCustomContrast(
    form.values.primaryColor,
    contrast.ratio,
  );
  const contrastNotes: FieldNote[] = contrastWarning
    ? [
        { tone: "warning", text: t("branding.contrast.title") },
        { tone: "warning", text: t("branding.contrast.body") },
      ]
    : [];
  const previewBranding = resolveBranding(
    {
      brand_names: form.values.brandNames,
      taglines: form.values.taglines,
    },
    locale,
    t("app.description"),
    getDefaultLocale(),
    SUPPORTED_LOCALES,
  );

  async function save(values: FormValues) {
    try {
      const color = values.primaryColor || null;
      let next = await updateBranding({
        brand_names: compactLocalized(values.brandNames),
        taglines: compactLocalized(values.taglines),
        primary_color: color,
        primary_shades: color ? [...generateColors(color)] : null,
        show_logo: values.showLogo,
        show_brand_name_with_logo: values.showBrandNameWithLogo,
      });
      const assetsChanged = Boolean(
        logoFile
        || faviconFile
        || (logoCleared && branding.logo_url)
        || (faviconCleared && branding.favicon_url),
      );
      if (logoFile) {
        await uploadBrandingAsset("logo", logoFile);
      } else if (logoCleared && branding.logo_url) {
        await deleteBrandingAsset("logo");
      }
      if (faviconFile) {
        await uploadBrandingAsset("favicon", faviconFile);
      } else if (faviconCleared && branding.favicon_url) {
        await deleteBrandingAsset("favicon");
      }
      if (assetsChanged) {
        next = await fetchPublicBranding();
      }
      publishBranding(next);
      form.markSaved();
      notify?.({
        type: "success",
        message: t("branding.title"),
        description: t("branding.save.success"),
      });
    } catch (err) {
      await load();
      presentSaveFailure(t, err, form.applyApiError);
    }
  }

  async function resetAll() {
    setResetting(true);
    try {
      publishBranding(await resetBranding());
      resetModal.close();
      notify?.({
        type: "success",
        message: t("branding.title"),
        description: t("branding.reset.success"),
      });
    } catch (err) {
      notify?.({
        type: "error",
        message: t("branding.title"),
        description: problemMessage(t, err, t("common.error")),
      });
    } finally {
      setResetting(false);
    }
  }

  return (
    <PageChrome
      title={t("branding.title")}
      description={t("branding.description")}
      status={!loading && failed ? "unloaded" : "ready"}
      onRetry={() => void load()}
      actions={
        canWrite?.can ? (
          <Group>
            <Button variant="default" onClick={resetModal.open}>
              {t("branding.reset")}
            </Button>
            <Button
              loading={form.submitting}
              onClick={() => void form.submit(save)}
            >
              {t("branding.save")}
            </Button>
          </Group>
        ) : undefined
      }
    >
      {loading ? <PageBodySkeleton rows={8} /> : null}
      {!loading && !failed ? (
        <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="xl">
          <Stack gap="lg">
            <Paper withBorder p="md">
              <PageTabs
                value={locale}
                onChange={setLocaleTab}
                tabs={LOCALE_CATALOG.map(({ code }) => ({
                  value: code,
                  label: t(`locale.label.${code}`),
                  panel: (
                    <Stack>
                      <TextField
                        label={t("branding.fields.name")}
                        maxLength={80}
                        editable={Boolean(canWrite?.can)}
                        {...form.fieldProps(`brandNames.${code}`)}
                        rightSection={
                          canWrite?.can && form.values.brandNames[code] ? (
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              onClick={() =>
                                form.setFieldValue(`brandNames.${code}`, "")
                              }
                            >
                              {t("branding.clear")}
                            </Button>
                          ) : undefined
                        }
                        rightSectionWidth={64}
                      />
                      <TextField
                        label={t("branding.fields.tagline")}
                        helper={t("branding.fields.tagline.help")}
                        maxLength={160}
                        editable={Boolean(canWrite?.can)}
                        {...form.fieldProps(`taglines.${code}`)}
                        rightSection={
                          canWrite?.can && form.values.taglines[code] ? (
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              onClick={() =>
                                form.setFieldValue(`taglines.${code}`, "")
                              }
                            >
                              {t("branding.clear")}
                            </Button>
                          ) : undefined
                        }
                        rightSectionWidth={64}
                      />
                    </Stack>
                  ),
                }))}
              >
                {({ list, panels }) => (
                  <Stack gap="sm">
                    {list}
                    {panels}
                  </Stack>
                )}
              </PageTabs>
            </Paper>

            <Paper withBorder p="md">
              <Stack>
                {canWrite?.can ? (
                <ColorField
                  label={t("branding.fields.color")}
                  notes={contrastNotes}
                  placeholder={DEFAULT_PRIMARY_COLOR}
                  swatches={[
                    "#228be6",
                    "#15aabf",
                    "#12b886",
                    "#fab005",
                    "#fa5252",
                    "#7950f2",
                  ]}
                  {...form.fieldProps("primaryColor")}
                />
                ) : (
                  <DisplayField
                    label={t("branding.fields.color")}
                    value={form.values.primaryColor || undefined}
                    notes={contrastNotes}
                  />
                )}
                <Group justify="space-between">
                  <Text size="xs" c="dimmed">
                    {t("branding.contrast.ratio", {
                      ratio: contrast.ratio.toFixed(2),
                    })}
                  </Text>
                  {canWrite?.can && form.values.primaryColor ? (
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      onClick={() => form.setFieldValue("primaryColor", "")}
                    >
                      {t("branding.clear")}
                    </Button>
                  ) : null}
                </Group>
                <SwitchField
                  label={t("branding.fields.showLogo")}
                  editable={Boolean(canWrite?.can)}
                  {...form.fieldProps("showLogo", {
                    type: "checkbox",
                  })}
                />
                <SwitchField
                  label={t("branding.fields.showName")}
                  editable={Boolean(canWrite?.can)}
                  {...form.fieldProps("showBrandNameWithLogo", {
                    type: "checkbox",
                  })}
                />
              </Stack>
            </Paper>

            <Paper withBorder p="md">
              <Stack>
                {canWrite?.can ? (
                <FileInput
                  label={t("branding.fields.logo")}
                  description={t("branding.fields.logo.help")}
                  accept="image/png,image/jpeg,image/svg+xml"
                  clearable
                  value={logoFile}
                  onChange={(file) => {
                    setLogoFile(file);
                    if (file) setLogoCleared(false);
                  }}
                />
                ) : (
                  <DisplayField
                    label={t("branding.fields.logo")}
                    description={t("branding.fields.logo.help")}
                    value={branding.logo_source ?? undefined}
                  />
                )}
                {canWrite?.can
                && showsRestoreAssetControl(
                  branding.logo_source,
                  Boolean(logoFile),
                  logoCleared,
                ) ? (
                  <Button
                    variant="light"
                    color="red"
                    onClick={() => {
                      setLogoFile(null);
                      setLogoCleared(true);
                    }}
                  >
                    {t("branding.assets.clearLogo")}
                  </Button>
                ) : null}
                {canWrite?.can ? (
                <FileInput
                  label={t("branding.fields.favicon")}
                  description={t("branding.fields.favicon.help")}
                  accept="image/png,image/vnd.microsoft.icon,.ico"
                  clearable
                  value={faviconFile}
                  onChange={(file) => {
                    setFaviconFile(file);
                    if (file) setFaviconCleared(false);
                  }}
                />
                ) : (
                  <DisplayField
                    label={t("branding.fields.favicon")}
                    description={t("branding.fields.favicon.help")}
                    value={branding.favicon_source ?? undefined}
                  />
                )}
                {canWrite?.can
                && showsRestoreAssetControl(
                  branding.favicon_source,
                  Boolean(faviconFile),
                  faviconCleared,
                ) ? (
                  <Button
                    variant="light"
                    color="red"
                    onClick={() => {
                      setFaviconFile(null);
                      setFaviconCleared(true);
                    }}
                  >
                    {t("branding.assets.clearFavicon")}
                  </Button>
                ) : null}
              </Stack>
            </Paper>
          </Stack>

          <Stack>
            <Text fw={600}>{t("branding.preview.title")}</Text>
            <Paper withBorder p="xl">
              <Stack>
                <Group>
                  {logoUrl && form.values.showLogo ? (
                    <Image
                      src={logoUrl}
                      alt={previewBranding.brandName}
                      h={48}
                      w="auto"
                      maw={180}
                      fit="contain"
                    />
                  ) : null}
                  {form.values.showBrandNameWithLogo ? (
                    <Title order={3}>{previewBranding.brandName}</Title>
                  ) : null}
                </Group>
                {previewBranding.tagline ? (
                  <Text c="dimmed">{previewBranding.tagline}</Text>
                ) : null}
                <Button
                  style={{
                    backgroundColor: previewColor,
                    color: contrast.foreground,
                  }}
                >
                  {t("branding.preview.action")}
                </Button>
                <Group gap="xs">
                  <Text size="xs" c="dimmed">
                    {t("branding.preview.favicon")}
                  </Text>
                  {faviconUrl ? (
                    <Image
                      src={faviconUrl}
                      alt=""
                      h={24}
                      w={24}
                      fit="contain"
                    />
                  ) : null}
                </Group>
                <Text size="xs" c="dimmed">
                  {t("branding.preview.only")}
                </Text>
              </Stack>
            </Paper>
          </Stack>
        </SimpleGrid>
      ) : null}

      <ConfirmActionModal
        opened={resetOpened}
        onClose={resetModal.close}
        title={t("branding.reset.confirmTitle")}
        body={t("branding.reset.confirmBody")}
        confirmLabel={t("branding.reset")}
        confirmColor="red"
        loading={resetting}
        onConfirm={() => void resetAll()}
      />
    </PageChrome>
  );
}
