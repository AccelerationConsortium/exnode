/**
 * A task's outputs on the Tasks page.
 *
 * The task row is the only record tying a run's time to where its images and
 * values went, so a path that does not show here is effectively lost to
 * whoever is looking for it.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TaskOutputs } from './TaskOutputs';

describe('TaskOutputs', () => {
  it('shows each output a read recorded, under its label', () => {
    render(
      <TaskOutputs
        result={{
          image_folder_paths: ['\\\\host\\data\\261112_154520_Experiment1\\261112_154520_Plate 2'],
          values_csv_path: '\\\\host\\data\\261112_160102_trypan_values\\261112_160102_trypan_values.csv',
          experiment_path: null,
          export_path: null,
        }}
      />,
    );

    expect(screen.getByText('Images')).toBeInTheDocument();
    expect(screen.getByText(/261112_154520_Plate 2$/)).toBeInTheDocument();
    expect(screen.getByText('Values')).toBeInTheDocument();
    expect(screen.getByText(/trypan_values\.csv$/)).toBeInTheDocument();
    // Nothing recorded, nothing shown: an empty "Experiment" label would read
    // as a save that lost its path.
    expect(screen.queryByText('Experiment')).not.toBeInTheDocument();
    expect(screen.queryByText('Export')).not.toBeInTheDocument();
  });

  it('renders nothing for a task that recorded no outputs', () => {
    const { container } = render(<TaskOutputs result={null} />);
    expect(container).toBeEmptyDOMElement();

    const { container: empty } = render(<TaskOutputs result={{ image_folder_paths: [] }} />);
    expect(empty).toBeEmptyDOMElement();
  });
});
