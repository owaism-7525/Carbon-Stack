// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ERC1155} from "@openzeppelin/contracts/token/ERC1155/ERC1155.sol";
import {ERC1155Holder} from "@openzeppelin/contracts/token/ERC1155/utils/ERC1155Holder.sol";
import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";

/// @title CarbonCredit
/// @notice Registry-backed carbon credit tokens. One token id per project and vintage, 1 token = 1 tonne.
/// @dev ACADEMIC PROTOTYPE. Intended for Base Sepolia with dummy data. Not audited. Not for real credits.
///
/// How tokens come to exist (the "tokenize and sync" model):
///  1. The registry holds the real credits in a custody account (a mock registry here).
///  2. The registry (its API signer, ATTESTOR_ROLE) signs a custody attestation: "these serials are in custody, this many tonnes".
///  3. The platform operator submits the attestation. The contract mints at most the attested amount, once per series.
///     Supply can never exceed what the registry says it holds.
///  4. To retire, the platform locks tokens for an order, retires the serials at the registry through its API,
///     then burns the locked tokens and records the registry's retirement reference on-chain.
/// Tokens are not freely transferable: they move only between the platform treasury and this contract's escrow,
/// because the underlying credit stays in registry custody until retirement.
contract CarbonCredit is ERC1155, ERC1155Holder, AccessControl, EIP712 {
    bytes32 public constant OPERATOR_ROLE = keccak256("OPERATOR_ROLE");
    bytes32 public constant ATTESTOR_ROLE = keccak256("ATTESTOR_ROLE");

    bytes32 private constant CUSTODY_TYPEHASH = keccak256(
        "Custody(uint256 id,string registry,string projectId,uint16 vintage,string serialFrom,string serialTo,uint256 custodyUnits,uint256 nonce,string consentRef)"
    );

    struct Series {
        string registry;
        string projectId;
        uint16 vintage;
        string serialFrom;
        string serialTo;
        uint256 custodyUnits; // tonnes the registry attested it holds
        uint256 minted;
        uint256 burned;
        bool exists;
        string consentRef; // the registry's written consent to tokenize (Verra, Gold Standard, ...)
    }

    struct Attestation {
        uint256 id;
        string registry;
        string projectId;
        uint16 vintage;
        string serialFrom;
        string serialTo;
        uint256 custodyUnits;
        uint256 nonce;
        string consentRef;
    }

    address public immutable treasury;
    bool public transfersOpen; // false: tokens only move treasury <-> escrow
    bool private _moving;

    mapping(uint256 => Series) private _series;
    mapping(uint256 => mapping(bytes32 => uint256)) public lockedFor; // id => orderId => units
    mapping(bytes32 => bool) public usedAttestation;

    event Tokenized(uint256 indexed id, uint256 units, uint256 custodyUnits, string registry, string projectId, uint16 vintage, string consentRef);
    event Locked(uint256 indexed id, bytes32 indexed orderId, uint256 units);
    event Unlocked(uint256 indexed id, bytes32 indexed orderId, uint256 units);
    event Retired(uint256 indexed id, bytes32 indexed orderId, uint256 units, string registryRetirementRef);

    error TransfersLocked();
    error BadAttestation();
    error NoConsent();
    error AttestationUsed();
    error ExceedsCustody();
    error SeriesMismatch();
    error NotEnoughLocked();
    error NotEnoughAvailable();

    constructor(address admin, address treasury_, address attestor)
        ERC1155("")
        EIP712("CarbonStackCredit", "1")
    {
        treasury = treasury_;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(OPERATOR_ROLE, admin);
        _grantRole(ATTESTOR_ROLE, attestor);
    }

    // ---- views ----
    function series(uint256 id) external view returns (Series memory) {
        return _series[id];
    }

    function liveSupply(uint256 id) external view returns (uint256) {
        return _series[id].minted - _series[id].burned;
    }

    function hashAttestation(Attestation calldata a) public view returns (bytes32) {
        return _hashTypedDataV4(
            keccak256(
                abi.encode(
                    CUSTODY_TYPEHASH,
                    a.id,
                    keccak256(bytes(a.registry)),
                    keccak256(bytes(a.projectId)),
                    a.vintage,
                    keccak256(bytes(a.serialFrom)),
                    keccak256(bytes(a.serialTo)),
                    a.custodyUnits,
                    a.nonce,
                    keccak256(bytes(a.consentRef))
                )
            )
        );
    }

    // ---- tokenize against registry custody ----
    function tokenize(Attestation calldata a, uint256 units, bytes calldata signature) external onlyRole(OPERATOR_ROLE) {
        if (bytes(a.consentRef).length == 0) revert NoConsent();
        bytes32 digest = hashAttestation(a);
        if (!hasRole(ATTESTOR_ROLE, ECDSA.recover(digest, signature))) revert BadAttestation();
        // replay protection is per (digest): an attestation with a new nonce is needed for each top-up
        if (usedAttestation[digest]) revert AttestationUsed();
        usedAttestation[digest] = true;

        Series storage s = _series[a.id];
        if (!s.exists) {
            s.exists = true;
            s.registry = a.registry;
            s.projectId = a.projectId;
            s.vintage = a.vintage;
            s.serialFrom = a.serialFrom;
            s.serialTo = a.serialTo;
            s.custodyUnits = a.custodyUnits;
            s.consentRef = a.consentRef;
        } else if (
            keccak256(bytes(s.projectId)) != keccak256(bytes(a.projectId)) || s.vintage != a.vintage
                || s.custodyUnits != a.custodyUnits
        ) {
            revert SeriesMismatch();
        }
        if (s.minted + units > s.custodyUnits) revert ExceedsCustody();
        s.minted += units;
        _mint(treasury, a.id, units, "");
        emit Tokenized(a.id, units, s.custodyUnits, s.registry, s.projectId, s.vintage, s.consentRef);
    }

    // ---- order lifecycle ----
    function lock(uint256 id, bytes32 orderId, uint256 units) external onlyRole(OPERATOR_ROLE) {
        if (balanceOf(treasury, id) < units) revert NotEnoughAvailable();
        _move(treasury, address(this), id, units);
        lockedFor[id][orderId] += units;
        emit Locked(id, orderId, units);
    }

    function unlock(uint256 id, bytes32 orderId, uint256 units) external onlyRole(OPERATOR_ROLE) {
        if (lockedFor[id][orderId] < units) revert NotEnoughLocked();
        lockedFor[id][orderId] -= units;
        _move(address(this), treasury, id, units);
        emit Unlocked(id, orderId, units);
    }

    /// @notice Burn locked tokens after the registry has retired the serials. Records the registry's reference.
    function retire(uint256 id, bytes32 orderId, uint256 units, string calldata registryRetirementRef)
        external
        onlyRole(OPERATOR_ROLE)
    {
        if (lockedFor[id][orderId] < units) revert NotEnoughLocked();
        lockedFor[id][orderId] -= units;
        _series[id].burned += units;
        _burn(address(this), id, units);
        emit Retired(id, orderId, units, registryRetirementRef);
    }

    function setTransfersOpen(bool open) external onlyRole(DEFAULT_ADMIN_ROLE) {
        transfersOpen = open;
    }

    // ---- internals ----
    function _move(address from, address to, uint256 id, uint256 units) private {
        _moving = true;
        uint256[] memory ids = new uint256[](1);
        uint256[] memory vals = new uint256[](1);
        ids[0] = id;
        vals[0] = units;
        _update(from, to, ids, vals);
        _moving = false;
    }

    function _update(address from, address to, uint256[] memory ids, uint256[] memory values) internal override {
        if (from != address(0) && to != address(0) && !transfersOpen && !_moving) revert TransfersLocked();
        super._update(from, to, ids, values);
    }

    function supportsInterface(bytes4 interfaceId) public view override(ERC1155, ERC1155Holder, AccessControl) returns (bool) {
        return super.supportsInterface(interfaceId);
    }
}
