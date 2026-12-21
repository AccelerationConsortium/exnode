import { api } from '@/lib/api';
import { IncubatorControls } from '@/pages/controls/IncubatorControls';
import type { ExNodeUIConfig } from './types';

export const incubatorConfig: ExNodeUIConfig = {
  name: 'incubator',
  // The ExNode TYPE's name, with no model in it: one type can serve several
  // incubator models. The Controls page appends the model from the device row.
  displayName: 'Incubator',
  ControlsPage: IncubatorControls,
  api: {
    basePath: '/incubator',
    methods: {
      status: () => api.incubatorStatus(),
      connect: (params?: { device_id?: number; driver?: string; profile?: string; timeout_s?: number; simulator?: boolean }) =>
        api.incubatorConnect(params ?? {}),
      disconnect: (params?: { simulator?: boolean }) => api.incubatorDisconnect(params ?? {}),
      stop: (params?: { simulator?: boolean }) => api.incubatorStop(params ?? {}),
      setTemperature: (params: { celsius: number; timeout_s?: number; simulator?: boolean }) =>
        api.incubatorSetTemperature(params),
      stopTemperatureControl: (params?: { timeout_s?: number; simulator?: boolean }) =>
        api.incubatorStopTemperatureControl(params ?? {}),
      maintenance: (params?: { timeout_s?: number; simulator?: boolean }) =>
        api.incubatorMaintenance(params ?? {}),
      openDrawer: (params: { drawer_id: number; timeout_s?: number; reserved?: boolean; plate_id?: number | null; simulator?: boolean }) =>
        api.incubatorOpenDrawer(params),
      closeDrawer: (params: { drawer_id: number; timeout_s?: number; plate_id?: number | null; simulator?: boolean }) =>
        api.incubatorCloseDrawer(params),
      readEnvironment: (params?: { timeout_s?: number; simulator?: boolean }) =>
        api.incubatorReadEnvironment(params ?? {}),
      accessState: () => api.incubatorAccessState(),
      releaseEStop: (params?: { simulator?: boolean }) => api.incubatorReleaseEStop(params ?? {}),
    },
  },
};
