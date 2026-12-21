/**
 * ExNode UI Registry
 * 
 * Central registry for ExNode Type UI components.
 * 
 * This module allows ExNode Types to register their UI components,
 * which are then dynamically loaded by the main application.
 * 
 * Usage:
 * 
 * 1. Create an ExNode Type UI module:
 *    ```typescript
 *    // src/exnode-registry/centrifuge.ts
 *    import { ExNodeUIConfig } from './types';
 *    import CentrifugeControls from '../pages/controls/CentrifugeControls';
 *    
 *    export const centrifugeConfig: ExNodeUIConfig = {
 *      name: 'centrifuge',
 *      displayName: 'Centrifuge',
 *      ControlsPage: CentrifugeControls,
 *    };
 *    ```
 * 
 * 2. Register in this file:
 *    ```typescript
 *    import { centrifugeConfig } from './centrifuge';
 *    registry.register(centrifugeConfig);
 *    ```
 * 
 * 3. The Controls page will automatically use the registered component
 *    when that ExNode Type is active.
 */

import { ExNodeUIConfig, ExNodeApiExtension } from './types';

class ExNodeUIRegistry {
  private configs: Map<string, ExNodeUIConfig> = new Map();
  
  /**
   * Register an ExNode Type's UI configuration
   */
  register(config: ExNodeUIConfig): void {
    if (this.configs.has(config.name)) {
      console.warn(`ExNode UI config '${config.name}' is already registered. Overwriting.`);
    }
    this.configs.set(config.name, config);
  }
  
  /**
   * Get UI configuration for an ExNode Type
   */
  get(name: string): ExNodeUIConfig | undefined {
    return this.configs.get(name);
  }
  
  /**
   * Get all registered UI configurations
   */
  getAll(): ExNodeUIConfig[] {
    return Array.from(this.configs.values());
  }
  
  /**
   * Get all ExNode Types that have a Controls page
   */
  getWithControls(): ExNodeUIConfig[] {
    return this.getAll().filter(c => c.ControlsPage);
  }
  
  /**
   * Get all registered ExNode Type names
   */
  getNames(): string[] {
    return Array.from(this.configs.keys());
  }
  
  /**
   * Check if an ExNode Type has a registered UI
   */
  has(name: string): boolean {
    return this.configs.has(name);
  }
  
  /**
   * Get API extension for an ExNode Type
   */
  getApi(name: string): ExNodeApiExtension | undefined {
    return this.configs.get(name)?.api;
  }
  
  /**
   * Get all additional routes from all ExNode Types
   */
  getAllRoutes(): Array<{ exnode: string; route: NonNullable<ExNodeUIConfig['routes']>[number] }> {
    const routes: Array<{ exnode: string; route: NonNullable<ExNodeUIConfig['routes']>[number] }> = [];
    
    for (const config of this.configs.values()) {
      if (config.routes) {
        for (const route of config.routes) {
          routes.push({ exnode: config.name, route });
        }
      }
    }
    
    return routes;
  }
}

// Singleton registry instance
export const exnodeUIRegistry = new ExNodeUIRegistry();

// Re-export types and per–ExNode configs (for tests or advanced use)
export * from './types';
export { centrifugeConfig } from './centrifuge';
export { incubatorConfig } from './incubator';

// =============================================================================
// ExNode Type UI Registrations
// =============================================================================
//
// Add imports and registrations for each ExNode Type below.
// Example:
//
// import { centrifugeConfig } from './centrifuge';
// import { plateHandlerConfig } from './plate-handler';
//
// exnodeUIRegistry.register(centrifugeConfig);
// exnodeUIRegistry.register(plateHandlerConfig);
//
// =============================================================================

import { centrifugeConfig } from './centrifuge';
import { incubatorConfig } from './incubator';

exnodeUIRegistry.register(centrifugeConfig);
exnodeUIRegistry.register(incubatorConfig);
