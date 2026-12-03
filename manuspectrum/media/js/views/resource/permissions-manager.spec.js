/**
 * Vitest unit spec: the project shadow of Arches' permissions-manager
 * component. A failed save shows the server's error in the editor's alert.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import ko from 'knockout';

vi.mock('arches', () => ({
    default: { urls: { resource_permission_data: '/perm' }, translations: {} },
}));
vi.mock('knockout-mapping', () => ({ default: { toJSON: JSON.stringify } }));
vi.mock('viewmodels/alert-json', () => ({
    default: function JsonErrorAlertViewModel(type, responseJSON) {
        this.type = type;
        this.responseJSON = responseJSON;
    },
}));
vi.mock('templates/views/resource/permissions/permissions-manager.htm', () => ({
    default: '',
}));
vi.mock('bindings/select2-query', () => ({}));

const ajax = vi.hoisted(() => vi.fn());
vi.mock('jquery', () => ({ default: { ajax } }));

let PermissionsManager;
beforeAll(async () => {
    const realRegister = ko.components.register;
    ko.components.register = (name, config) => {
        PermissionsManager = config.viewModel;
    };
    await import('./permissions-manager.js');
    ko.components.register = realRegister;
});

const request = () => {
    const handlers = {};
    const promise = {
        done: (fn) => ((handlers.done = fn), promise),
        fail: (fn) => ((handlers.fail = fn), promise),
    };
    return { promise, handlers };
};

describe('permissions-manager shadow', () => {
    let alert;
    let vm;
    let save;

    beforeEach(() => {
        ajax.mockReset();
        const initial = request();
        ajax.mockReturnValueOnce(initial.promise);
        alert = vi.fn();
        vm = new PermissionsManager({
            resourceId: () => 'r1',
            alert,
            creator: 1,
        });
        vm._currentPermissions = { identities: [] };
        vm.dirty(true);
        save = request();
        ajax.mockReturnValueOnce(save.promise);
    });

    it('shows the server error in the editor alert when the save is refused', () => {
        vm.updatePermissions();
        const body = { title: 'Refused', message: 'Shared record' };
        save.handlers.fail({ responseJSON: body });
        expect(alert).toHaveBeenCalledTimes(1);
        expect(alert.mock.calls[0][0].type).toBe('ep-alert-red');
        expect(alert.mock.calls[0][0].responseJSON).toBe(body);
    });

    it('does not throw when the failure carries no JSON body', () => {
        vm.updatePermissions();
        expect(() => save.handlers.fail({})).not.toThrow();
        expect(alert.mock.calls[0][0].responseJSON).toBeUndefined();
    });
});
