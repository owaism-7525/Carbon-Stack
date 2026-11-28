// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";

/// @title ReconciliationAnchor
/// @notice Publishes the Merkle root of each reconciliation run (registry custody vs token supply vs ledger).
contract ReconciliationAnchor is AccessControl {
    bytes32 public constant OPERATOR_ROLE = keccak256("OPERATOR_ROLE");

    struct Run { bytes32 root; uint256 mismatches; uint64 at; }
    Run[] public runs;

    event Anchored(uint256 indexed index, bytes32 root, uint256 mismatches);

    constructor(address admin) {
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(OPERATOR_ROLE, admin);
    }

    function anchor(bytes32 root, uint256 mismatches) external onlyRole(OPERATOR_ROLE) returns (uint256 index) {
        index = runs.length;
        runs.push(Run(root, mismatches, uint64(block.timestamp)));
        emit Anchored(index, root, mismatches);
    }

    function count() external view returns (uint256) {
        return runs.length;
    }
}
