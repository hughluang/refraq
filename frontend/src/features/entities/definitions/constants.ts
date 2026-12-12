import type { AttributeType } from "@/features/entities/definitions/types";

export const EMPTY_ATTRIBUTE: {
  type: AttributeType;
  name: string;
  display_name: string;
  required: boolean;
  unique: boolean;
  indexed: boolean;
  access_patterns: string[];
  business_key: boolean;
  description: string;
  max_length: string;
  precision: string;
  scale: string;
  dictionary_id: string;
  dictionary_name: string;
  dictionary_display_name: string;
  dictionary_deprecated: boolean;
  behind: boolean;
  target_entity_id: string;
  target_name: string;
  target_table_name: string;
  reference_key_type: "" | "string" | "integer";
  reference_max_length: string;
} = {
  type: "string",
  name: "",
  display_name: "",
  required: false,
  unique: false,
  indexed: false,
  access_patterns: [],
  business_key: false,
  description: "",
  max_length: "",
  precision: "",
  scale: "",
  dictionary_id: "",
  dictionary_name: "",
  dictionary_display_name: "",
  dictionary_deprecated: false,
  behind: false,
  target_entity_id: "",
  target_name: "",
  target_table_name: "",
  reference_key_type: "",
  reference_max_length: "",
};

export const DROP_TABLE_PERMISSION = "entity:drop_table";
export const ACCESS_MANAGE_PERMISSION = "entity:access_manage";
export const DATA_READ_PERMISSION = "entity:data_read";
