/**
 * Centrifuge ExNode — UI registry config (generic / fallback).
 * API methods delegate to `@/lib/api` (fetchApi + shared error handling).
 */

import { api } from '@/lib/api';
import type { ExNodeUIConfig } from './types';

/** Skeleton centrifuge type — usable as fallback or for other centrifuge hardware. */
export const centrifugeConfig: ExNodeUIConfig = {
  name: 'centrifuge',
  displayName: 'Centrifuge',
  api: {
    basePath: '/centrifuge',
    methods: {
      status: () => api.centrifugeStatus(),
      connect: (params?: { device_id?: number; driver?: string; profile?: string; timeout_s?: number; simulator?: boolean }) =>
        api.connect(params ?? {}),
      disconnect: (params?: { simulator?: boolean }) => api.disconnect(params ?? {}),
      stop: (params?: { simulator?: boolean }) => api.stop(params ?? {}),
      spin: (params: {
        velocity_percent: number;
        time_seconds: number;
        accel_percent?: number;
        decel_percent?: number;
        timeout_s?: number;
        simulator?: boolean;
      }) => api.centrifugeSpin(params),
      spinCycle: (params: {
        velocity_percent: number;
        time_seconds: number;
        accel_percent?: number;
        decel_percent?: number;
        timeout_s?: number;
        simulator?: boolean;
      }) => api.centrifugeSpinCycle(params),
      doorOpen: (params?: { bucket_number?: number; timeout_s?: number; simulator?: boolean }) =>
        api.centrifugeDoorOpen(params ?? {}),
      doorClose: (params?: { timeout_s?: number; simulator?: boolean }) => api.centrifugeDoorClose(params ?? {}),
      loadPlate: (params?: {
        bucket_number?: number;
        gripper_offset?: number;
        plate_height?: number;
        speed?: number;
        options?: number;
        timeout_s?: number;
        simulator?: boolean;
      }) => api.centrifugeLoadPlate(params ?? {}),
      unloadPlate: (params?: {
        bucket_number?: number;
        gripper_offset?: number;
        plate_height?: number;
        speed?: number;
        options?: number;
        timeout_s?: number;
        simulator?: boolean;
      }) => api.centrifugeUnloadPlate(params ?? {}),
      home: (params?: { timeout_s?: number; simulator?: boolean }) => api.home(params ?? {}),
      park: (params?: { timeout_s?: number; simulator?: boolean }) => api.centrifugePark(params ?? {}),
      switchDriver: (params: { driver: string; profile?: string; timeout_s?: number }) => api.switchDriver(params),
      releaseEStop: (params?: { simulator?: boolean }) => api.centrifugeReleaseEStop(params ?? {}),
    },
  },
};
