/**
 * ExNode Registry Types
 * 
 * Type definitions for the ExNode Type registry system.
 * This allows dynamic loading of ExNode-specific UI components.
 */

import { ComponentType } from 'react';

/**
 * Metadata about an ExNode Type from the backend
 */
export interface ExNodeTypeInfo {
  name: string;
  module_path: string;
  has_ui: boolean;
  has_adapters: boolean;
  device_roles: string[];
  unit_operations: string[];
}

/**
 * UI component registration for an ExNode Type
 */
export interface ExNodeUIConfig {
  /** Unique identifier matching the backend ExNode Type name */
  name: string;
  
  /** Human-readable display name */
  displayName: string;
  
  /** Main controls page component */
  ControlsPage?: ComponentType;
  
  /** Dashboard widgets specific to this ExNode Type */
  DashboardWidgets?: ComponentType[];
  
  /** Additional routes for this ExNode Type */
  routes?: ExNodeRoute[];
  
  /** API extension for this ExNode Type */
  api?: ExNodeApiExtension;
}

/**
 * Additional route for an ExNode Type
 */
export interface ExNodeRoute {
  path: string;
  component: ComponentType;
  title: string;
  icon?: ComponentType<{ className?: string }>;
}

/**
 * API extension for ExNode-specific endpoints
 */
export interface ExNodeApiExtension {
  /** Base path for this ExNode Type's API (e.g., '/centrifuge') */
  basePath: string;
  
  /** Custom API methods */
  methods: Record<string, (...args: unknown[]) => Promise<unknown>>;
}

/**
 * Response from /api/exnode-types endpoint
 */
export interface ExNodeTypesResponse {
  types: ExNodeTypeInfo[];
  total: number;
}
